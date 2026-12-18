import { useEffect, useState } from 'react';
import { apiClient } from '@/lib/auth';
import { attemptSummary, questionStatus } from '@/lib/feedbackState.mjs';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { MathText } from '@/components/MathText';
import AttemptSummary from './AttemptSummary';
import AnswerComparison from './AnswerComparison';
import FeedbackPanel, { hasWrittenFeedback } from './FeedbackPanel';
import ScoreBreakdown from './ScoreBreakdown';
import { QuestionStatusBadge } from './QuestionStatus';

export default function StudentFeedbackPreview({ moduleId, studentId, attempt, submitted }) {
  const [open, setOpen] = useState(false);
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button variant="outline" size="sm">Student view</Button></DialogTrigger>
    <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-4xl">
      <DialogTitle>Student view · Attempt {attempt}</DialogTitle>
      <DialogDescription>Feedback currently visible to {studentId}. Unsaved changes and private drafts are excluded.</DialogDescription>
      {open && <Preview key={JSON.stringify([moduleId, studentId, attempt])}
        moduleId={moduleId} studentId={studentId} attempt={attempt} submitted={submitted} />}
    </DialogContent>
  </Dialog>;
}

function Preview({ moduleId, studentId, attempt, submitted }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    let active = true;
    Promise.all([
      apiClient.get(`/api/student/modules/${moduleId}/questions`),
      apiClient.get(`/api/ai-feedback/teacher/module/${moduleId}/student-preview?student_id=${encodeURIComponent(studentId)}`),
    ]).then(([questions, response]) => {
      const rows = (response.data ?? response).filter(row => row.attempt === attempt);
      const feedback = Object.fromEntries(rows.map(row => [row.question_id, row]));
      if (active) setData({ questions: questions.data ?? questions, feedback });
    }).catch(() => { if (active) setData({ error: true }); });
    return () => { active = false; };
  }, [moduleId, studentId, attempt]);
  if (!data) return <p role="status">Loading feedback…</p>;
  if (data.error) return <p role="alert">Unable to load the student view. Close and reopen to retry.</p>;
  const { questions, feedback } = data;
  const stats = attemptSummary(questions, feedback, submitted);
  if (!stats.released) return <p>No results are visible for this attempt yet.</p>;
  return <>
    <AttemptSummary attempt={attempt} stats={stats} />
    {questions.map((question, index) => {
      const item = feedback[question.id];
      return <section key={question.id} className="space-y-3 border-t py-4">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <strong>Question {index + 1}</strong>
          <QuestionStatusBadge status={questionStatus(item, true)} />
          {item && <ScoreBreakdown feedback={item} questionNumber={index + 1} />}
        </div>
        <MathText>{question.text ?? question.question_text}</MathText>
        {item && <AnswerComparison question={question} feedback={item} />}
        {item && hasWrittenFeedback(item) && <FeedbackPanel feedback={item} />}
      </section>;
    })}
  </>;
}
