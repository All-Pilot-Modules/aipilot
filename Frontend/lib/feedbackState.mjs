// Only the queue can distinguish a recoverable provider error from an exhausted job.
export function feedbackCounts(status, attempt) {
  if (!status || Number(status.attempt) !== Number(attempt)) {
    return { failed: 0, retrying: 0 };
  }
  return {
    failed: status.feedback_failed || 0,
    retrying: status.feedback_retrying || 0,
  };
}

// One status per question card, used for its colour and label. Scores the
// teacher has hidden arrive as null, so they fall through to a neutral
// "reviewed" instead of leaking correctness through the colour.
export function questionStatus(feedback, isAnswered) {
  if (!isAnswered) return 'unanswered';
  if (!feedback || ['pending', 'generating'].includes(feedback.generation_status)) return 'pending';
  if (['failed', 'timeout'].includes(feedback.generation_status)) return 'unavailable';

  const grade = releasedPoints(feedback);
  if (grade) return grade.status;
  let ratio = null;
  const awarded = feedback.teacher_grade?.points_awarded;
  if (awarded != null && feedback.points_possible) {
    ratio = awarded / feedback.points_possible;
  } else {
    const score = feedback.correctness_score ?? feedback.score;
    if (score != null) ratio = score / 100;
    else if (feedback.is_correct != null) ratio = feedback.is_correct ? 1 : 0;
  }

  if (ratio == null) return 'reviewed';
  if (ratio >= 1) return 'correct';
  return ratio > 0 ? 'partial' : 'incorrect';
}

// Submission counts include answers whose results are still private.
// Only released scores contribute to either side of the points fraction.
export function attemptSummary(questions, feedback, submittedCount) {
  let earned = 0;
  let possible = 0;
  let graded = 0;
  let released = 0;
  for (const question of questions) {
    const item = feedback[question.id];
    if (!available(item)) continue;
    released++;
    const grade = releasedPoints(item, question.points);
    if (!grade) continue;
    const { points, max } = grade;
    earned += points;
    possible += max;
    graded++;
  }
  const submitted = Math.max(submittedCount ?? questions.length, released);
  const percentage = possible ? scorePercentage(earned, possible) : null;
  return {
    submitted, released, graded,
    skipped: Math.max(0, questions.length - submitted),
    earned: Number(earned.toFixed(3)), possible: Number(possible.toFixed(3)),
    percentage,
  };
}

export function scorePercentage(points, max) {
  return Number((100 * points / max).toFixed(2));
}

function available(item) {
  return item && item.released !== false && (item.teacher_grade ||
    (!item.fallback && (!item.generation_status || item.generation_status === 'completed')));
}

export function releasedPoints(item, questionPoints) {
  if (!available(item)) return null;
  const max = item.points_possible ?? questionPoints;
  const score = item.correctness_score ?? item.score;
  const points = item.teacher_grade
    ? item.teacher_grade.points_awarded
    : item.points_earned ?? (score == null ? null : score * max / 100);
  if (!Number.isFinite(points) || !Number.isFinite(max) || max <= 0) return null;
  return { points, max, percentage: scorePercentage(points, max), status: points >= max ? 'correct' : points > 0 ? 'partial' : 'incorrect' };
}

// Group by attempt before matching feedback. Each submitted question contributes once.
export function teacherAttempts(questions, answers, feedbackByAnswerId) {
  const groups = new Map();
  for (const answer of answers) {
    if (answer.is_mastery) continue;
    const attempt = Number(answer.attempt || 1);
    if (!groups.has(attempt)) groups.set(attempt, new Map());
    const group = groups.get(attempt);
    const prior = group.get(answer.question_id);
    if (!prior || prior.submitted_at <= answer.submitted_at) group.set(answer.question_id, answer);
  }
  return [...groups].sort(([a], [b]) => a - b).map(([attempt, group]) => {
    const feedback = {};
    let answered = 0;
    let teacher = 0;
    const counts = { correct: 0, partial: 0, incorrect: 0 };
    for (const question of questions) {
      const answer = group.get(question.id);
      if (!answer) continue;
      answered++;
      const item = feedbackByAnswerId[answer.id];
      feedback[question.id] = item;
      const grade = releasedPoints(item, question.points);
      if (!grade) continue;
      counts[grade.status]++;
      if (item.teacher_grade || item.teacher_approved) teacher++;
    }
    const stats = attemptSummary(questions, feedback, answered);
    return { attempt, ...stats, ...counts, teacher, pending: answered - stats.graded };
  });
}
