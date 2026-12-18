import test from 'node:test';
import assert from 'node:assert/strict';
import { teacherAttempts, attemptSummary, feedbackCounts, questionStatus } from '../../lib/feedbackState.mjs';

test('active automatic retries are separate from exhausted failures', () => {
  assert.deepEqual(feedbackCounts({ attempt: 1, feedback_failed: 0, feedback_retrying: 1 }, 1), { failed: 0, retrying: 1 });
  assert.deepEqual(feedbackCounts({ attempt: 1, feedback_failed: 1, feedback_retrying: 0 }, 1), { failed: 1, retrying: 0 });
});
test('another attempt or unavailable status does not show a false failure', () => {
  assert.deepEqual(feedbackCounts({ attempt: 2, feedback_failed: 3 }, 1), { failed: 0, retrying: 0 });
  assert.deepEqual(feedbackCounts(null, 1), { failed: 0, retrying: 0 });
});

const done = (fields) => ({ generation_status: 'completed', ...fields });

test('question status follows the score, preferring the teacher grade', () => {
  assert.equal(questionStatus(done({ correctness_score: 100 }), true), 'correct');
  assert.equal(questionStatus(done({ correctness_score: 40 }), true), 'partial');
  assert.equal(questionStatus(done({ correctness_score: 0 }), true), 'incorrect');
  assert.equal(questionStatus(done({ is_correct: true }), true), 'correct');
  assert.equal(questionStatus(done({ correctness_score: 0, points_possible: 2,
    teacher_grade: { points_awarded: 2 } }), true), 'correct');
});
test('question status never reveals correctness the teacher hid', () => {
  assert.equal(questionStatus(done({ correctness_score: null, is_correct: null }), true), 'reviewed');
});
test('question status covers unanswered, pending and failed feedback', () => {
  assert.equal(questionStatus(done({ correctness_score: 100 }), false), 'unanswered');
  assert.equal(questionStatus(undefined, true), 'pending');
  assert.equal(questionStatus({ generation_status: 'generating' }, true), 'pending');
  assert.equal(questionStatus({ generation_status: 'failed' }, true), 'unavailable');
});

test('one percent and fractional percentages never mean full credit', () => {
  for (const score of [0.5, 1, 8]) {
    assert.equal(questionStatus(done({ score, is_correct: false }), true), 'partial');
  }
});

const questions = Array.from({ length: 8 }, (_, id) => ({ id, points: 1 }));

test('only released graded work contributes, with teacher points taking precedence', () => {
  const stats = attemptSummary(questions, {
    0: done({ score: 17, teacher_grade: { points_awarded: 1 } }),
    1: done({ released: false, score: 0 }),
    2: { generation_status: 'generating', score: 0 },
    3: done({ fallback: true, score: 0 }),
  }, 8);
  assert.deepEqual(stats, { submitted: 8, released: 1, graded: 1, skipped: 0, earned: 1, possible: 1, percentage: 100 });
});

test('zero and partial grades count, skipped questions stay separate', () => {
  const stats = attemptSummary(questions, {
    0: done({ points_possible: 3, points_earned: 1.5 }),
    1: done({ score: 100, teacher_grade: { points_awarded: 0 } }),
  }, 2);
  assert.equal(stats.percentage, 37.5);
  assert.equal(stats.skipped, 6);
  assert.equal(stats.graded, 2);
});

test('hidden grades and answer keys do not generate a percentage', () => {
  const stats = attemptSummary(questions, {
    0: done({ teacher_grade: { points_awarded: null } }),
    1: done({ answer_key_only: true, score: null }),
  }, 8);
  assert.equal(stats.percentage, null);
  assert.equal(stats.released, 2);
});

test('teacher and student totals use the same weighted, released grades', () => {
  const items = [{ id: 'a', points: 3 }, { id: 'b', points: 1 }, { id: 'c', points: 5 }];
  const results = {
    a: done({ teacher_grade: { points_awarded: 0.5 }, points_earned: 3, score: 100 }),
    b: done({ points_earned: 0.22, score: 0 }),
    c: done({ released: false, score: 100 }),
  };
  const [teacher] = teacherAttempts(items, items.map(({ id }) => ({ id, question_id: id, attempt: 2 })), results);
  const student = attemptSummary(items, results, 3);
  assert.equal(teacher.percentage, 18);
  assert.equal(teacher.percentage, student.percentage);
  assert.equal(teacher.earned, student.earned);
  assert.equal(teacher.possible, 4);
  assert.equal(teacher.pending, 1);
  assert.equal(teacher.partial, 2);
});

test('private results and practice never lower a submitted grade', () => {
  const [teacher] = teacherAttempts(questions, [
    { id: 'x', question_id: 0, attempt: 1 },
    { id: 'y', question_id: 0, attempt: 1, is_mastery: true },
  ], { x: done({ released: false, score: 0 }), y: done({ score: 100 }) });
  assert.equal(teacher.percentage, null);
  assert.equal(teacher.pending, 1);
  assert.equal(teacher.skipped, 7);
});
