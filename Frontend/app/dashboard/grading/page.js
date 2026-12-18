'use client';

import { Suspense, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { ChevronLeft, ChevronRight, CircleCheck, LockKeyhole, RefreshCw } from 'lucide-react';
import { attemptSummary, releasedPoints } from '@/lib/feedbackState.mjs';
import StudentFeedbackPreview from '@/components/student/StudentFeedbackPreview';
import { MathText } from '@/components/MathText';
import { AppSidebar } from '@/components/app-sidebar';
import { SiteHeader } from '@/components/site-header';
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar';
import { useAuth } from '@/context/AuthContext';
import { apiClient } from '@/lib/auth';

const baseButton = 'inline-flex min-h-10 items-center justify-center gap-1 rounded-md border px-3 sm:px-4 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-55 disabled:cursor-not-allowed';
const button = baseButton + ' border-border bg-secondary text-secondary-foreground hover:bg-tertiary';
const primary = baseButton + ' border-transparent bg-primary text-primary-foreground enabled:hover:brightness-95 disabled:bg-muted disabled:text-muted-foreground disabled:opacity-100';
const field = 'rounded-md border border-foreground/30 bg-background px-3 py-2 text-base focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary';
const checkbox = 'size-[18px] shrink-0 cursor-pointer accent-primary';

function formatAnswer(answer, options) {
  if (answer == null || answer === '') return '—';
  if (Array.isArray(answer)) return answer.map(part => formatAnswer(part, options)).join(', ');
  if (typeof answer === 'object') {
    const value = answer.text_response ?? answer.text ?? answer.selected_option_id ??
      answer.selected_option_ids ?? answer.selected_options ?? answer.selected_option;
    if (value != null) return formatAnswer(value, options);
    return Object.entries(answer).map(([key, part]) => `${key}: ${formatAnswer(part)}`).join('\n');
  }
  const option = Array.isArray(options) ? options.find(o => o.id === answer) : options?.[answer];
  return option ? `${answer}: ${option.text ?? option}` : String(answer);
}

function ready(row) {
  return row.ai_generation_status === 'completed' && !row.ai_feedback?.fallback;
}

function pending(row) {
  return row.requires_teacher_review && !row.released;
}

function gradeItem(row) {
  return {
    teacher_grade: row.teacher_grade,
    points_possible: row.question_points,
    points_earned: row.ai_suggested_score,
    score: row.ai_score,
    generation_status: row.ai_generation_status,
    fallback: row.ai_feedback?.fallback,
  };
}

function initialGrade(row) {
  const points = releasedPoints(gradeItem(row))?.points ?? '';
  const text = row.teacher_grade ? row.teacher_grade.feedback_text : row.ai_feedback_explanation;
  return { points: String(points), text: text ?? '' };
}

function valid(row, grade) {
  const n = Number(grade.points);
  return grade.points.trim() !== '' && Number.isFinite(n) && n >= 0 && n <= row.question_points;
}

function Question({ row, number, edit, onEdit, onSave, checked, onCheck, busy }) {
  const draft = pending(row);
  const reviewable = draft && ready(row);
  const graded = row.teacher_grade || (ready(row) && row.released);
  const grade = edit ?? initialGrade(row);
  const editing = !graded || !!edit;
  const criteria = Object.entries(row.ai_criterion_scores || {});
  const unavailable = row.ai_feedback?.fallback || ['failed', 'timeout'].includes(row.ai_generation_status);
  const approved = row.ai_feedback?.teacher_approved;
  const label = draft ? (reviewable ? 'Private draft' : unavailable ? 'Draft unavailable' : 'Preparing draft')
    : row.teacher_grade ? 'Teacher graded' : approved ? 'Teacher approved' : graded ? 'AI graded' : 'Needs grading';

  return <article data-selected={checked}
    className="mt-6 min-w-0 space-y-4 rounded-xl border border-foreground/15 bg-card px-4 shadow-sm sm:px-5 [overflow-wrap:anywhere] data-[selected=true]:border-primary data-[selected=true]:ring-1 data-[selected=true]:ring-primary" aria-label={`Question ${number}`}>
    <div data-selected={checked}
      className="-mx-4 flex flex-wrap items-center justify-between gap-2 rounded-t-[11px] border-b border-foreground/15 bg-tertiary px-4 py-2.5 text-sm text-tertiary-foreground sm:-mx-5 sm:px-5 data-[selected=true]:bg-primary data-[selected=true]:text-primary-foreground">
      <label className="flex min-h-8 items-center gap-3 text-base font-semibold has-[input]:cursor-pointer">
        {reviewable && <input type="checkbox" aria-label={`Select question ${number}`} className={checkbox + " checked:accent-primary-foreground"}
          checked={checked} disabled={busy} onChange={onCheck} />}
        Question {number}
      </label>
      <div className="flex items-center gap-4">
        <span className="inline-flex items-center gap-1.5 font-medium">
          {graded ? <CircleCheck size={16} aria-hidden="true" /> : reviewable && <LockKeyhole size={15} aria-hidden="true" />}
          {label}
        </span>
        {graded && <strong className="rounded border border-current/30 px-2 py-1 tabular-nums">{initialGrade(row).points}/{row.question_points}</strong>}
      </div>
    </div>
    <MathText className="whitespace-pre-wrap text-lg font-semibold">{row.question_text}</MathText>
    {row.image_url && <img src={row.image_url} alt={`Question ${number} illustration`} className="max-h-80 max-w-full rounded-md" />}
    <dl className="grid gap-3 sm:grid-cols-2 sm:gap-4">
      {['Student answer', 'Reference answer'].map((title, index) => (
        <div key={title} className="min-w-0 rounded-lg border border-foreground/20">
          <dt className="rounded-t-lg border-b border-foreground/15 bg-muted/60 px-4 py-2 text-sm font-semibold">{title}</dt>
          <dd className="px-4 py-3"><MathText className="whitespace-pre-wrap text-base leading-relaxed">
            {formatAnswer(index ? row.correct_answer : row.student_answer, row.question_options)}
          </MathText></dd>
        </div>
      ))}
    </dl>
    {!row.teacher_grade && ready(row) && criteria.length > 0 && <details className="rounded-lg border border-foreground/20 px-4 py-3 text-sm">
      <summary className="cursor-pointer font-medium">AI rubric</summary>
      <dl className="mt-3 space-y-3">
        {criteria.map(([name, detail]) => <div key={name}>
          <dt className="flex justify-between gap-4 capitalize">
            {name.replaceAll('_', ' ')} <span>{detail?.score ?? String(detail)} / {detail?.out_of ?? '—'}</span>
          </dt>
          {detail?.reasoning && <dd className="mt-1 text-muted-foreground">{detail.reasoning}</dd>}
        </div>)}
      </dl>
    </details>}
    {draft && !reviewable ? (
      <p className="pb-5 text-sm text-muted-foreground">{unavailable ? 'No usable AI draft. Check the grading status before release.' : 'Refresh when the draft is ready.'}</p>
    ) : editing ? (
      <form className="-mx-4 space-y-3 rounded-b-xl border-t border-foreground/15 bg-muted/30 p-4 sm:-mx-5 sm:px-5" onSubmit={event => { event.preventDefault(); onSave(); }}>
        <label className="block text-sm font-semibold">
          {draft ? 'Draft feedback' : 'Feedback'}
          <textarea className={field + ' mt-2 block min-h-24 max-h-80 w-full resize-y font-normal leading-relaxed [field-sizing:content]'} rows={3}
            value={grade.text} disabled={busy} onChange={e => onEdit({ ...grade, text: e.target.value })} />
        </label>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            Points
            <input className={field + ' w-20 tabular-nums sm:w-24'} type="number" min="0" max={row.question_points}
              step="any" disabled={busy} value={grade.points} onChange={e => onEdit({ ...grade, points: e.target.value })} />
            / {row.question_points}
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {edit && <button type="button" className={button} disabled={busy} onClick={() => onEdit(null)}>
              {graded ? 'Cancel' : 'Reset'}
            </button>}
            <button className={primary} disabled={busy || ((!draft || edit) && !valid(row, grade))}>
              {draft ? (edit ? 'Release to Student' : 'Approve As-Is') : graded ? 'Update Grade' : 'Save Grade'}
            </button>
          </div>
        </div>
        {edit && !valid(row, grade) && <p role="alert" className="text-sm">Enter points from 0 to {row.question_points}.</p>}
      </form>
    ) : (
      <div className="-mx-4 flex flex-wrap items-start justify-between gap-4 rounded-b-xl border-t border-foreground/15 bg-muted/30 p-4 sm:-mx-5 sm:px-5">
        {grade.text && <div className="min-w-0 flex-1 basis-72">
          <p className="mb-1 text-sm font-semibold text-primary">{row.teacher_grade ? 'Teacher feedback' : 'AI feedback'}</p>
          <MathText className="whitespace-pre-wrap text-base leading-relaxed">{grade.text}</MathText>
        </div>}
        <button className={button} disabled={busy} onClick={() => onEdit(grade)}>Edit grade and feedback</button>
      </div>
    )}
  </article>;
}

function Grading({ name, moduleId }) {
  const { user, isAuthenticated } = useAuth();
  const teacherId = user?.id || user?.sub;
  const [module, setModule] = useState(null);
  const [rows, setRows] = useState([]);
  const [studentId, setStudentId] = useState(null);
  const [selected, setSelected] = useState([]);
  const [edits, setEdits] = useState({});
  const [search, setSearch] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!teacherId || !isAuthenticated) return;
    let active = true;
    async function load() {
      setLoading(true);
      setError('');
      try {
        const response = await apiClient.get(`/api/modules?teacher_id=${encodeURIComponent(teacherId)}`);
        const found = (response?.data || response).find(m => moduleId
          ? m.id === moduleId : m.name.toLowerCase() === name?.toLowerCase());
        if (!found) throw new Error('Module not found.');
        const result = await apiClient.get(`/api/student-answers/module/${found.id}/final-submissions`);
        if (!active) return;
        setModule(found);
        setRows((result?.data || result).submissions);
        setSelected([]);
      } catch (err) {
        if (active) setError(err.message || 'Could not load submissions.');
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => { active = false; };
  }, [name, moduleId, teacherId, isAuthenticated, refresh]);

  const roster = useMemo(() => {
    const students = new Map();
    for (const row of rows) {
      if (!students.has(row.student_id)) students.set(row.student_id, []);
      students.get(row.student_id).push(row);
    }
    return students;
  }, [rows]);
  const answers = roster.get(studentId);
  const summary = useMemo(() => {
    if (!answers) return null;
    const questions = answers.map(row => ({ id: row.answer_id, points: row.question_points }));
    const feedback = Object.fromEntries(answers.filter(row => row.released && (row.teacher_grade || ready(row)))
      .map(row => [row.answer_id, gradeItem(row)]));
    return attemptSummary(questions, feedback, answers.length);
  }, [answers]);
  const drafts = answers?.filter(row => pending(row) && ready(row)) ?? [];
  const chosen = drafts.filter(row => selected.includes(row.answer_id));
  const invalid = chosen.some(row => edits[row.answer_id] && !valid(row, edits[row.answer_id]));
  const visible = [...roster].filter(([id]) => id.toLowerCase().includes(search.trim().toLowerCase()));

  async function save(items) {
    if (busy || !items.length) return;
    const review = pending(items[0]);
    const changes = items.map(row => {
      const edit = edits[row.answer_id];
      const data = { answer_id: row.answer_id };
      if (edit) {
        if (!row.teacher_grade || edit.points !== initialGrade(row).points) data.points_awarded = Number(edit.points);
        data.feedback_text = edit.text.trim();
      }
      return data;
    });
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (review) {
        const params = new URLSearchParams({ module_id: module.id, student_id: studentId });
        await apiClient.post(`/api/student-answers/review/release-selected?${params}`, changes);
      } else {
        const { answer_id, ...grade } = changes[0];
        const params = new URLSearchParams({ answer_id, teacher_id: teacherId });
        await apiClient.post(`/api/student-answers/teacher-grade?${params}`, grade);
      }
      const saved = new Map(changes.map(change => [change.answer_id, change]));
      setRows(previous => previous.map(row => {
        const change = saved.get(row.answer_id);
        if (!change) return row;
        const teacher_grade = change.feedback_text === undefined ? row.teacher_grade : {
          points_awarded: change.points_awarded ?? row.teacher_grade?.points_awarded,
          feedback_text: change.feedback_text,
        };
        return {
          ...row, teacher_grade, released: true, requires_teacher_review: false,
          ai_feedback: review ? { ...row.ai_feedback, teacher_approved: true } : row.ai_feedback,
        };
      }));
      setSelected(previous => previous.filter(id => !saved.has(id)));
      setEdits(previous => Object.fromEntries(Object.entries(previous).filter(([id]) => !saved.has(id))));
      setNotice(review ? `Released ${items.length} ${items.length === 1 ? 'answer' : 'answers'} to ${studentId}.` : 'Grade saved.');
    } catch (err) {
      setError(err.message || 'Could not save. Your edits are still here.');
    } finally {
      setBusy(false);
    }
  }

  if (!name && !moduleId) return <p>Select a module to start grading.</p>;
  if (loading) return <p role="status">Loading submissions…</p>;
  return <>
    <div className="flex flex-wrap items-center justify-between gap-3">
      {answers ? <button className="flex min-h-10 items-center gap-1 text-sm hover:underline" disabled={busy}
        onClick={() => { setStudentId(null); setSelected([]); setNotice(''); setError(''); }}>
        <ChevronLeft size={16} /> All students
      </button> : <h1 className="text-2xl font-semibold tracking-tight">Final submissions</h1>}
      <button className={button} disabled={busy} onClick={() => { setRefresh(r => r + 1); setNotice(''); }}><RefreshCw size={15} aria-hidden="true" /> Refresh</button>
    </div>
    {answers ? <>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight [overflow-wrap:anywhere]">{studentId}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{module.name} · Attempt {answers[0].attempt} · {summary.graded} of {answers.length} graded</p>
          {summary.percentage != null && <p className="mt-1 text-sm font-medium tabular-nums">
            {summary.percentage}%{summary.graded < answers.length && ' on graded work'} · {summary.earned} / {summary.possible} points
          </p>}
        </div>
        <StudentFeedbackPreview moduleId={module.id} studentId={studentId} attempt={answers[0].attempt} submitted={answers.length} />
        <Link className="text-sm font-medium text-primary underline underline-offset-4" href={`/dashboard/students/${encodeURIComponent(studentId)}?module=${encodeURIComponent(module.name)}`}>Student details</Link>
      </div>
      <div className="sticky top-0 z-10 rounded-lg border-foreground/20 bg-card has-[input]:border has-[input]:shadow-sm sm:px-4">
        {drafts.length > 0 && <div className="flex flex-wrap items-center justify-between gap-2 px-2 py-2 sm:px-0">
          <label className="flex min-h-10 items-center gap-2 text-sm font-medium">
            <input type="checkbox" className={checkbox} disabled={busy}
              checked={chosen.length === drafts.length}
              ref={el => { if (el) el.indeterminate = chosen.length > 0 && chosen.length < drafts.length; }}
              onChange={e => setSelected(e.target.checked ? drafts.map(row => row.answer_id) : [])} />
            Select all ({drafts.length})
          </label>
          <button className={primary} disabled={!chosen.length || busy || invalid} onClick={() => save(chosen)}>
            Release selected ({chosen.length})
          </button>
        </div>}
        {invalid && <p className="pb-2 text-sm">Check the points on the selected answers before release.</p>}
        {error && <p role="alert" className="py-2 font-medium">{error}</p>}
        <p role="status" className="text-sm text-muted-foreground empty:hidden py-2">{busy ? 'Saving…' : notice}</p>
      </div>
      {answers.map((row, index) => <Question key={row.answer_id} number={index + 1} row={row}
        busy={busy} edit={edits[row.answer_id]} onEdit={edit => {
          setEdits(prev => ({ ...prev, [row.answer_id]: edit }));
          setNotice('');
        }}
        onSave={() => save([row])} checked={selected.includes(row.answer_id)}
        onCheck={() => setSelected(ids => ids.includes(row.answer_id)
          ? ids.filter(id => id !== row.answer_id) : [...ids, row.answer_id])} />)}
    </> : <>
      {error ? <p role="alert" className="mt-6">{error}</p> : <>
        <p className="mt-2 text-muted-foreground">{module?.name} · {roster.size} {roster.size === 1 ? 'student' : 'students'}</p>
        {roster.size > 0 && <input className={field + ' mt-6 w-full sm:max-w-sm'} type="search" aria-label="Search student IDs"
          placeholder="Search student IDs" value={search} onChange={event => setSearch(event.target.value)} />}
        <div className="mt-6 divide-y overflow-hidden rounded-xl border border-foreground/20">
          {!visible.length && <p className="p-5 text-muted-foreground">{roster.size ? 'No matching students.' : 'Students appear here after submitting their final attempt.'}</p>}
          {visible.map(([id, list]) => {
            const count = list.filter(row => pending(row) && ready(row)).length;
            const done = list.filter(row => row.teacher_grade || (ready(row) && row.released)).length;
            return <button key={id} onClick={() => setStudentId(id)}
              className="flex w-full items-center justify-between gap-3 px-4 py-5 text-left hover:bg-tertiary">
              <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{id}</span>
              <span className="flex shrink-0 items-center gap-3 text-sm text-muted-foreground">
                <span>{count > 0 && <span className="font-medium text-primary">{count} to review · </span>}{done}/{list.length} graded</span>
                <ChevronRight size={16} className="text-primary" />
              </span>
            </button>;
          })}
        </div>
      </>}
    </>}
  </>;
}

function GradingPageContent() {
  const params = useSearchParams();
  const name = params.get('module');
  const moduleId = params.get('moduleId');
  return <SidebarProvider style={{ '--sidebar-width': '18rem', '--header-height': '3rem' }}>
    <AppSidebar variant="inset" />
    <SidebarInset className="min-w-0">
      <SiteHeader />
      <div className="mx-auto w-full max-w-5xl px-3 py-6 sm:px-8">
        <Grading key={name || moduleId} name={name} moduleId={name ? null : moduleId} />
      </div>
    </SidebarInset>
  </SidebarProvider>;
}

export default function GradingPage() {
  return <Suspense fallback={<p>Loading grading…</p>}><GradingPageContent /></Suspense>;
}
