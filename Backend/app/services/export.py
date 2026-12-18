"""
Module Export Service
Exports comprehensive module data to Excel format
"""
from collections import defaultdict
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List
from uuid import UUID

from sqlalchemy.orm import Session
from xlsxwriter import Workbook

from app.models.module import Module
from app.models.question import Question
from app.models.student_answer import StudentAnswer
from app.models.ai_feedback import AIFeedback
from app.models.student_enrollment import StudentEnrollment
from app.models.survey_response import SurveyResponse
from app.models.teacher_grade import TeacherGrade
from app.services.answer_key_visibility import answer_key_entries
from app.services.feedback_visibility import get_max_attempts


def _answer_text(value):
    """Decode both the student test payload and older stored answers."""
    if isinstance(value, dict):
        for key in ('selected_option_id', 'selected_option', 'selected_options',
                    'text_response', 'text', 'answer_text', 'selected_text'):
            if key in value:
                text = _answer_text(value[key])
                if text.strip():
                    return text
        for key in ('blanks', 'sub_answers'):
            if key in value:
                parts = value[key]
                if isinstance(parts, list):
                    parts = dict(enumerate(parts, 1))
                return _answer_text(parts)
        return '\n'.join(f'{key}: {text}' for key, part in value.items()
                         if (text := _answer_text(part)).strip())
    if isinstance(value, list):
        return ', '.join(_answer_text(item) for item in value)
    return '' if value is None or not str(value).strip() else str(value)


# Treat user-entered content as literal text, even when it starts with "=".
EXCEL_OPTIONS = {'strings_to_formulas': False, 'strings_to_urls': False}


class ModuleExportService:
    def export_module_to_excel(self, db: Session, module_id: UUID) -> BytesIO:
        """
        Export all module data to Excel with multiple sheets

        Args:
            db: Database session
            module_id: UUID of the module to export

        Returns:
            BytesIO object containing the Excel file
        """
        # Fetch all data
        module = db.query(Module).filter(Module.id == module_id).first()
        if not module:
            raise ValueError(f"Module with ID {module_id} not found")

        questions = db.query(Question).filter(Question.module_id == module_id).order_by(
            Question.question_order, Question.generated_at, Question.id
        ).all()
        grades = {str(key): points for key, points in db.query(
            TeacherGrade.answer_id, TeacherGrade.points_awarded
        ).filter(TeacherGrade.module_id == module_id)}
        enrollments = self._fetch_enrollments(db, module_id)
        answers = self._fetch_answers(db, module_id)
        feedback = self._fetch_feedback(db, module_id)
        surveys = self._fetch_surveys(db, module_id)
        performance = self._calculate_performance(answers, feedback, len(questions))

        output = BytesIO()
        with Workbook(output, EXCEL_OPTIONS) as book:
            self._write_module_overview(book, module, questions, enrollments, answers)
            self._write_full_report(book, module, questions, enrollments, answers, feedback, grades)
            self._write_sheet(book, 'Performance Summary', performance)
            for attempt, rows in sorted(answers.items()):
                self._write_sheet(book, f'Answers - Attempt {attempt}', rows)
            self._write_sheet(book, 'Questions', self._question_rows(questions))
            self._write_sheet(book, 'Student Enrollments', enrollments)
            self._write_sheet(book, 'AI Feedback', feedback)
            self._write_sheet(book, 'Survey Responses', surveys)

        output.seek(0)
        return output

    def _write_full_report(self, book, module, questions, enrollments, answers, feedback, grades):
        """One visible row per student and question, with attempts side by side."""
        sheet = book.add_worksheet('Full Report')
        count = max(get_max_attempts(module), max(answers, default=0))
        fields = ['Student Answer', 'AI Feedback', 'AI Grade', 'Teacher Grade']
        labels = ['Student ID', 'Question Text', 'Reference Answer'] + fields * count
        widths = [17, 34, 29] + [27, 36, 13, 16] * count
        group = book.add_format({'bold': True, 'align': 'center', 'valign': 'vcenter', 'bottom': 1})
        heading = book.add_format({'bold': True, 'valign': 'vcenter', 'text_wrap': True, 'bottom': 1})
        cell = book.add_format({'valign': 'top', 'text_wrap': True})
        percent = book.add_format({'valign': 'top', 'align': 'center', 'num_format': '0%'})
        points_formats = {}
        sheet.merge_range(0, 0, 0, 2, 'Student and question', group)
        for n in range(count):
            start = 3 + n * len(fields)
            sheet.merge_range(0, start, 0, start + len(fields) - 1, f'Attempt {n + 1}', group)
        for i, (label, width) in enumerate(zip(labels, widths)):
            sheet.set_column(i, i, width)
            sheet.write_string(1, i, label, heading)
        sheet.set_row(0, 24)
        sheet.set_row(1, 32)
        sheet.freeze_panes(2, 2)
        sheet.set_landscape()
        sheet.set_paper(8)  # A3
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(0, 1)

        by_answer = {item['Answer ID']: item for item in feedback}
        by_student = defaultdict(dict)
        for n, rows in answers.items():
            for row in rows:
                by_student[row['Student ID']][row['Question ID'], n] = row
        students = set(by_student).union(item['Student ID'] for item in enrollments)
        references = {}
        for q in questions:
            entries = answer_key_entries(q)
            references[q.id] = '\n'.join(
                f"{entry['label']}: {entry['text']}" if q.type in ('multi_part', 'fill_blank')
                else entry['text'] for entry in entries
            ) or q.correct_answer or ''

        index = 1
        for student in sorted(students):
            for q in questions:
                index += 1
                sheet.write_string(index, 0, str(student), cell)
                sheet.write_string(index, 1, q.text, cell)
                sheet.write_string(index, 2, references[q.id], cell)
                for n in range(1, count + 1):
                    col = 3 + (n - 1) * len(fields)
                    answer = by_student[student].get((str(q.id), n))
                    if not answer:
                        sheet.write_string(index, col, 'Not attempted', cell)
                        continue
                    sheet.write_string(index, col, answer['Student Answer'], cell)
                    ai = by_answer.get(answer['Answer ID'])
                    if ai:
                        sheet.write_string(index, col + 1, _answer_text(ai['Feedback']), cell)
                        if ai['Score'] != '':
                            sheet.write_number(index, col + 2, ai['Score'] / 100, percent)
                    points = grades.get(answer['Answer ID'])
                    if points is not None:
                        if q.points not in points_formats:
                            points_formats[q.points] = book.add_format({
                                'valign': 'top', 'align': 'center', 'num_format': f'General" / {q.points:g}"',
                            })
                        sheet.write_number(index, col + 3, points, points_formats[q.points])
        if index > 1:
            sheet.autofilter(1, 0, index, len(labels) - 1)

    def _question_rows(self, questions):
        result = []
        for q in questions:
            data = {
                'Question ID': str(q.id),
                'Type': q.type,
                'Question Text': q.text,
                'Status': q.status,
                'AI Generated': 'Yes' if q.is_ai_generated else 'No',
                'Learning Outcome': q.learning_outcome or '',
                'Bloom Taxonomy': q.bloom_taxonomy or '',
                'Slide Number': q.slide_number or '',
            }

            # Add MCQ specific fields
            if q.type in ('mcq', 'mcq_multiple') and isinstance(q.options, dict):
                data['Correct Answer'] = q.correct_option_id or (q.extended_config or {}).get('correct_option_ids') or q.correct_answer or ''
                for key, value in q.options.items():
                    data[f'Option {key}'] = value
            else:
                data['Correct Answer'] = q.correct_answer or ''

            result.append(data)

        return result

    def _fetch_enrollments(self, db: Session, module_id: UUID) -> List[Dict[str, Any]]:
        """Fetch all student enrollments"""
        enrollments = db.query(StudentEnrollment).filter(
            StudentEnrollment.module_id == module_id
        ).all()

        result = []
        for e in enrollments:
            result.append({
                'Student ID': e.student_id,
                'Enrolled At': e.enrolled_at.strftime('%Y-%m-%d %H:%M:%S') if e.enrolled_at else '',
                'Consent Status': self._get_consent_status(e.waiver_status),
                'Consent Submitted At': e.consent_submitted_at.strftime('%Y-%m-%d %H:%M:%S') if e.consent_submitted_at else ''
            })

        return result

    def _fetch_answers(self, db: Session, module_id: UUID) -> Dict[int, list]:
        answers = db.query(StudentAnswer, Question.text, Question.type).join(
            Question, StudentAnswer.question_id == Question.id
        ).filter(StudentAnswer.module_id == module_id).order_by(
            StudentAnswer.student_id, Question.question_order, Question.id
        ).all()

        attempts = defaultdict(list)
        for answer, question_text, question_type in answers:
            attempts[answer.attempt].append({
                'Student ID': answer.student_id,
                'Question Text': question_text,
                'Student Answer': _answer_text(answer.answer) or 'No response',
                'Question Type': question_type,
                'Submitted At': answer.submitted_at.strftime('%Y-%m-%d %H:%M:%S') if answer.submitted_at else '',
                'Question ID': str(answer.question_id),
                'Answer ID': str(answer.id),
            })
        return attempts

    def _fetch_feedback(self, db: Session, module_id: UUID) -> List[Dict[str, Any]]:
        """Fetch all AI feedback"""
        feedback = db.query(AIFeedback, StudentAnswer.student_id).join(
            StudentAnswer, AIFeedback.answer_id == StudentAnswer.id
        ).filter(StudentAnswer.module_id == module_id).all()

        result = []
        for fb, student_id in feedback:
            # Extract feedback text from feedback_data JSONB
            feedback_text = ''
            strengths = ''
            improvements = ''

            if fb.feedback_data:
                feedback_text = fb.feedback_data.get('explanation', '') or fb.feedback_data.get('feedback', '')
                strengths = fb.feedback_data.get('strengths', '')
                improvements = fb.feedback_data.get('areas_for_improvement', '') or fb.feedback_data.get('improvements', '')

            result.append({
                'Feedback ID': str(fb.id),
                'Answer ID': str(fb.answer_id),
                'Student ID': student_id,
                'Is Correct': 'Yes' if fb.is_correct else 'No' if fb.is_correct is not None else 'Pending',
                'Score': fb.score if fb.score is not None else '',
                'Feedback': feedback_text,
                'Strengths': strengths,
                'Improvements': improvements,
                'Generated At': fb.generated_at.strftime('%Y-%m-%d %H:%M:%S') if fb.generated_at else ''
            })

        return result

    def _fetch_surveys(self, db: Session, module_id: UUID) -> List[Dict[str, Any]]:
        """Fetch all survey responses"""
        surveys = db.query(SurveyResponse).filter(
            SurveyResponse.module_id == module_id
        ).all()

        result = []
        for survey in surveys:
            data = {
                'Student ID': survey.student_id,
                'Submitted At': survey.submitted_at.strftime('%Y-%m-%d %H:%M:%S') if survey.submitted_at else ''
            }

            # Add each survey response as a column
            if survey.responses:
                for key, value in survey.responses.items():
                    data[f'Q: {key}'] = value

            result.append(data)

        return result

    def _calculate_performance(self, answers, feedback, total_questions):
        grades = {row['Answer ID']: row for row in feedback}
        students = defaultdict(lambda: defaultdict(list))
        for attempt, rows in answers.items():
            for row in rows:
                students[row['Student ID']][attempt].append(grades.get(row['Answer ID'], {}))

        result = []
        for student, attempts in sorted(students.items()):
            row = {'Student ID': student, 'Total Questions': total_questions}
            averages = {}
            for n in sorted({1, 2, *answers}):
                items = attempts.get(n, [])
                scores = [g['Score'] for g in items if g.get('Score') not in (None, '')]
                if scores:
                    averages[n] = sum(scores) / len(scores)
                row[f'Answered (Attempt {n})'] = len(items)
                row[f'Correct (Attempt {n})'] = sum(g.get('Is Correct') == 'Yes' for g in items)
                row[f'Avg Score (Attempt {n})'] = round(averages[n], 2) if scores else None
            row['Improvement'] = round(averages[2] - averages[1], 2) if 1 in averages and 2 in averages else None
            row['Completion %'] = round(len(attempts.get(1, [])) * 100 / total_questions, 2) if total_questions else 0
            result.append(row)
        return result

    def _write_module_overview(self, book, module, questions, enrollments, answers):
        fields = {
            'Module Name': module.name,
            'Total Questions': len(questions),
            'Total Students Enrolled': len(enrollments),
            'Total Answers': sum(map(len, answers.values())),
            **{f'Total Answers (Attempt {n})': len(answers.get(n, [])) for n in sorted({1, 2, *answers})},
            'Description': module.description or '',
            'Access Code': module.access_code or '',
            'Created At': module.created_at.strftime('%Y-%m-%d %H:%M:%S') if module.created_at else '',
            'Due Date': module.due_date.strftime('%Y-%m-%d') if module.due_date else '',
            'Consent Required': 'Yes' if module.consent_required else 'No',
            'Chatbot Enabled': 'Yes' if module.chatbot_instructions else 'No',
            'Export Date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        self._write_sheet(book, 'Module Overview', [{'Field': k, 'Value': v} for k, v in fields.items()])

    def _write_sheet(self, book, name, rows):
        if not rows:
            return
        sheet = book.add_worksheet(name)
        overview = name == 'Module Overview'
        columns = list(dict.fromkeys(key for row in rows for key in row))
        sheet.freeze_panes(1, int(not overview))
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(0)
        sheet.set_footer('&L' + name + '&R&P / &N')
        if not overview:
            sheet.autofilter(0, 0, len(rows), len(columns) - 1)

        base = {'valign': 'vcenter', 'text_wrap': True, 'align': 'left', 'indent': 1}
        header = book.add_format({**base, 'bold': True, 'bottom': 1})
        sheet.set_row(0, 34)
        for i, col in enumerate(columns):
            is_answer = col == 'Student Answer' or (col.startswith('Attempt ') and col.endswith(' Answer'))
            width = min(54, max(16, len(col) + 6, max(len(str(r.get(col, ''))) + 4 for r in rows)))
            if overview:
                width = 34 if i == 0 else 68
            elif is_answer or col in ('Question Text', 'Feedback'):
                width = 48
            sheet.set_column(i, i, width)
            sheet.write_string(0, i, col, header)
            style = {**base, 'bold': overview and i == 0}
            if col == 'Completion %':
                style['num_format'] = '0.00"%"'
            fmt = book.add_format(style)
            for j, row in enumerate(rows, 1):
                value = row.get(col)
                if isinstance(value, (list, dict)):
                    value = _answer_text(value)
                if isinstance(value, str):
                    sheet.write_string(j, i, value, fmt)
                else:
                    sheet.write(j, i, value, fmt)

    def _get_consent_status(self, waiver_status):
        """Convert waiver status code to readable text"""
        status_map = {
            1: 'Agreed',
            2: 'Declined',
            3: 'Not Eligible',
            None: 'Not Submitted'
        }
        return status_map.get(waiver_status, 'Unknown')

    def export_feedback_specific(self, db: Session, module_id: UUID) -> BytesIO:
        """
        Export feedback-specific format showing all attempts and feedback for each student/question

        Format: One row per student per question with columns for each attempt
        Columns: Student ID | Question | Correct Answer | Attempt 1 Answer | Attempt 1 Feedback |
                 Attempt 2 Answer | Attempt 2 Feedback | ... (up to 5 attempts)

        Args:
            db: Database session
            module_id: UUID of the module to export

        Returns:
            BytesIO object containing the Excel file
        """
        # Fetch module
        module = db.query(Module).filter(Module.id == module_id).first()
        if not module:
            raise ValueError(f"Module with ID {module_id} not found")

        # Get all questions for this module
        questions = db.query(Question).filter(Question.module_id == module_id).order_by(Question.generated_at).all()

        # Get all answers for this module
        answers = db.query(StudentAnswer).filter(StudentAnswer.module_id == module_id).all()

        # Get all feedback
        feedback_map = {}
        feedbacks = db.query(AIFeedback).join(
            StudentAnswer, AIFeedback.answer_id == StudentAnswer.id
        ).filter(StudentAnswer.module_id == module_id).all()

        for fb in feedbacks:
            feedback_map[fb.answer_id] = fb

        # Organize answers by student and question
        student_question_answers = {}
        for answer in answers:
            key = (answer.student_id, str(answer.question_id))
            if key not in student_question_answers:
                student_question_answers[key] = {}
            student_question_answers[key][answer.attempt] = answer

        # Get unique students
        students = sorted(set(answer.student_id for answer in answers))

        # Build export data
        export_data = []

        for student_id in students:
            for question in questions:
                row = {
                    'Student ID': student_id,
                    'Question Text': question.text,
                    'Question Type': question.type,
                }

                row['Correct Answer'] = (
                    question.correct_option_id or (question.extended_config or {}).get('correct_option_ids')
                    or question.correct_answer or 'Not specified'
                )

                # Add data for each attempt (up to 5)
                key = (student_id, str(question.id))
                attempts_data = student_question_answers.get(key, {})

                for attempt_num in range(1, 6):  # Attempts 1-5
                    attempt_answer = attempts_data.get(attempt_num)

                    if attempt_answer:
                        row[f'Attempt {attempt_num} Answer'] = _answer_text(attempt_answer.answer) or 'No response'

                        # Add feedback if exists
                        fb = feedback_map.get(attempt_answer.id)
                        if fb:
                            data = fb.feedback_data or {}
                            row[f'Attempt {attempt_num} Feedback'] = (
                                data.get('explanation') or data.get('feedback') or data
                            )
                            row[f'Attempt {attempt_num} Score'] = fb.score if fb.score is not None else 'N/A'
                            row[f'Attempt {attempt_num} Correct'] = 'Yes' if fb.is_correct else 'No' if fb.is_correct is not None else 'N/A'
                        else:
                            row[f'Attempt {attempt_num} Feedback'] = 'No feedback'
                            row[f'Attempt {attempt_num} Score'] = 'N/A'
                            row[f'Attempt {attempt_num} Correct'] = 'N/A'
                    else:
                        row[f'Attempt {attempt_num} Answer'] = 'Not attempted'
                        row[f'Attempt {attempt_num} Feedback'] = ''
                        row[f'Attempt {attempt_num} Score'] = ''
                        row[f'Attempt {attempt_num} Correct'] = ''

                export_data.append(row)

        # Create Excel file
        output = BytesIO()

        with Workbook(output, EXCEL_OPTIONS) as book:
            self._write_sheet(book, 'Feedback Report', export_data or [{'Message': 'No student data found for this module'}])

        output.seek(0)
        return output


# Singleton instance
module_export_service = ModuleExportService()
