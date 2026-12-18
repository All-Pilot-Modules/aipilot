"""Read the actual Excel cells without requiring a second spreadsheet library."""
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from app.api.routes.export import get_export_summary
from app.models.student_answer import StudentAnswer
from app.services.export import module_export_service


def read_sheet(file, name):
    with ZipFile(file) as book:
        strings = [''.join(s.itertext()) for s in ET.fromstring(book.read('xl/sharedStrings.xml'))]
        sheets = ET.fromstring(book.read('xl/workbook.xml')).findall('.//{*}sheet')
        index = [s.get('name') for s in sheets].index(name) + 1
        sheet = ET.fromstring(book.read(f'xl/worksheets/sheet{index}.xml'))
        rows = []
        for row in sheet.findall('.//{*}row'):
            values = {}
            for cell in row.findall('{*}c'):
                assert cell.find('{*}f') is None
                value = cell.findtext('{*}v')
                values[cell.get('r').rstrip('0123456789')] = strings[int(value)] if cell.get('t') == 's' else value
            rows.append(values)
        return [{label: row.get(col) for col, label in rows[0].items()} for row in rows[1:]]


def test_module_answer_cells(db_session, test_module, student_answer_mcq, student_answer_text):
    student_answer_mcq.answer = {'selected_option_id': 'B'}
    written = '=1+1 is an expression. ' + 'Long response. ' * 25
    student_answer_text.answer = {'text_response': written}
    db_session.flush()
    report = module_export_service.export_module_to_excel(db_session, test_module.id)
    rows = read_sheet(report, 'Answers - Attempt 1')
    assert {r['Student Answer'] for r in rows} == {'B', written}
    feedback = module_export_service.export_feedback_specific(db_session, test_module.id)
    assert {r['Attempt 1 Answer'] for r in read_sheet(feedback, 'Feedback Report')} == {'B', written}


def test_separate_later_attempts(db_session, test_module, student_answer_mcq):
    for attempt, answer in enumerate([
        {'selected_options': ['A', 'C']},
        {'blanks': {'1': 'zero', '2': 0}},
        {'sub_answers': {'1a': {'selected_option_id': 'B'}, '1b': 'Paris'}},
        {'text': 'Legacy text'},
    ], 2):
        db_session.add(StudentAnswer(student_id=student_answer_mcq.student_id, module_id=test_module.id,
                                     question_id=student_answer_mcq.question_id, attempt=attempt, answer=answer))
    db_session.flush()
    report = module_export_service.export_module_to_excel(db_session, test_module.id)
    for n, expected in enumerate(['B', 'A, C', '1: zero\n2: 0', '1a: B\n1b: Paris', 'Legacy text'], 1):
        rows = read_sheet(report, f'Answers - Attempt {n}')
        assert [r['Student Answer'] for r in rows] == [expected]
    summary = read_sheet(report, 'Performance Summary')[0]
    assert summary['Answered (Attempt 2)'] == summary['Answered (Attempt 5)'] == '1'
    preview = get_export_summary(test_module.id, db_session)
    assert preview['total_answers'] == 5
    with ZipFile(report) as book:
        sheets = ET.fromstring(book.read('xl/workbook.xml')).findall('.//{*}sheet')
        assert preview['sheets'] == [s.get('name') for s in sheets]


def test_full_report_pairs_grades_by_answer(db_session, test_module, student_answer_mcq, teacher_user, short_question):
    from app.models.ai_feedback import AIFeedback
    from app.models.teacher_grade import TeacherGrade

    first = student_answer_mcq
    second = StudentAnswer(student_id=first.student_id, question_id=first.question_id,
                           module_id=test_module.id, attempt=2, answer={'selected_option_id': 'C'})
    db_session.add(second)
    db_session.flush()
    db_session.add(AIFeedback(answer_id=first.id, score=100, feedback_data={'explanation': 'Correct.'}))
    db_session.add(TeacherGrade(answer_id=second.id, student_id=first.student_id,
                                question_id=first.question_id, module_id=test_module.id,
                                graded_by=teacher_user.id, points_awarded=0))
    db_session.flush()
    report = module_export_service.export_module_to_excel(db_session, test_module.id)
    with ZipFile(report) as book:
        strings = [''.join(s.itertext()) for s in ET.fromstring(book.read('xl/sharedStrings.xml'))]
        names = [item.get('name') for item in ET.fromstring(book.read('xl/workbook.xml')).findall('.//{*}sheet')]
        assert names[:2] == ['Module Overview', 'Full Report']
        assert 'All Details' not in names
        sheet = ET.fromstring(book.read('xl/worksheets/sheet2.xml'))
        cells = {}
        for cell in sheet.findall('.//{*}c'):
            value = cell.findtext('{*}v')
            if value is not None:
                cells[cell.get('r')] = strings[int(value)] if cell.get('t') == 's' else value
        assert cells['D1'] == 'Attempt 1' and cells['H1'] == 'Attempt 2'
        assert not sheet.findall('.//{*}row[@hidden="1"]')
        assert sheet.find('.//{*}autoFilter') is not None
        assert cells['A4'] == str(first.student_id)
        assert cells['B4'] == short_question.text
        assert [cells.get(f'{col}3') for col in 'ABCDEFGHIJK'] == [
            str(first.student_id), 'What is the capital of France?', 'B. Paris',
            'B', 'Correct.', '1', None, 'C', None, None, '0',
        ]
