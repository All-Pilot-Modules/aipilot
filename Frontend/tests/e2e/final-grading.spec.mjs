import { test, expect } from '@playwright/test';

for (const mode of ['manual', 'review', 'approve', 'bulk', 'selected', 'automatic']) {
  test(`final submission – ${mode}`, async ({ page, context }) => {
    const token = `e30.${Buffer.from(JSON.stringify({ sub: 'teacher', exp: 4102444800 })).toString('base64url')}.test`;
    await context.addCookies([{ name: 'token', value: token, url: 'http://127.0.0.1:3100' }]);
    await page.addInitScript(() => sessionStorage.setItem('user', JSON.stringify({ id: 'teacher', name: 'Test teacher', can_create_modules: true })));
    const held = ['review', 'approve', 'bulk', 'selected'].includes(mode);
    const row = {
      student_id: 'Student-101', attempt: 2, answer_id: 'final', question_id: 'q1',
      question_text: 'What is two plus two?', question_type: 'short_answer', question_points: 1,
      student_answer: { text: 'Four' }, correct_answer: 'Four',
      ai_generation_status: mode === 'manual' ? null : 'completed',
      ai_feedback_explanation: mode === 'manual' ? null : 'Good reasoning',
      ai_suggested_score: mode === 'manual' ? null : 1, ai_score: mode === 'manual' ? null : 100, released: !held, requires_teacher_review: held,
    };
    const submissions = [row];
    if (mode === 'selected') {
      for (let i = 2; i <= 3; i++) submissions.push({
        ...row, answer_id: 'answer-' + i, question_id: 'q' + i, question_text: 'Question text ' + i,
      });
    }
    const writes = [];
    await context.route('**/*', route => {
      const request = route.request();
      const url = new URL(request.url());
      if (!url.pathname.startsWith('/api/')) return url.port === '3100' ? route.continue() : route.abort();
      if (url.pathname === '/api/modules') return route.fulfill({ json: [{ id: 'm1', name: 'Calculus', teacher_id: 'teacher' }] });
      if (url.pathname.endsWith('/final-submissions')) return route.fulfill({ json: { submissions } });
      if (request.method() === 'POST' && url.pathname.includes('/student-answers/')) {
        writes.push({ url, body: request.postDataJSON() });
      }
      return route.fulfill({ json: {} });
    });
    await page.goto('/dashboard/grading?module=Calculus&moduleId=m1');
    await page.getByRole('button', { name: /Student-101/ }).click();
    await expect(page.getByText('What is two plus two?')).toBeVisible();
    const approve = page.getByRole('button', { name: 'Approve As-Is' });
    await expect(approve).toHaveCount(held ? submissions.length : 0);
    if (mode === 'selected') {
      await page.getByLabel('Select question 1').check();
      await page.getByLabel('Select question 3').check();
      await page.getByLabel('Draft feedback').first().fill('Updated feedback');
      await page.getByRole('spinbutton').first().fill('0');
      await page.getByRole('button', { name: 'Release selected (2)' }).click();
      await expect(page.getByText('Released 2 answers to Student-101.')).toBeVisible();
      await expect(page.getByText('Teacher approved', { exact: true })).toBeVisible();
      expect(writes[0].body).toEqual([
        { answer_id: 'final', feedback_text: 'Updated feedback', points_awarded: 0 },
        { answer_id: 'answer-3' },
      ]);
      await expect(page.getByLabel('Select question 2')).not.toBeChecked();
      await expect(approve).toHaveCount(1);
      await page.setViewportSize({ width: 375, height: 810 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
      return;
    }
    if (mode === 'automatic') {
      await expect(page.getByText('Good reasoning')).toBeVisible();
      expect(writes).toHaveLength(0);
      return;
    }
    if (mode === 'manual' || mode === 'review') {
      await page.getByRole('spinbutton').fill('0.5');
      await page.getByRole('button', { name: mode === 'manual' ? 'Save Grade' : 'Release to Student' }).click();
      await expect(page.getByText('0.5/1', { exact: true }).first()).toBeVisible();
      expect([writes[0].body].flat()[0].points_awarded).toBe(0.5);
      await page.getByRole('button', { name: 'Edit grade and feedback' }).click();
      await expect(page.getByRole('spinbutton')).toHaveValue('0.5');
      await page.getByRole('textbox', { name: 'Feedback', exact: true }).fill('Revised comment');
      await page.getByRole('button', { name: 'Update Grade' }).click();
      await expect(page.getByText('Revised comment')).toBeVisible();
      await expect(page.getByText('0.5/1', { exact: true })).toBeVisible();
      expect(writes[1].body).toEqual({ feedback_text: 'Revised comment' });
    } else {
      if (mode === 'bulk') await page.getByLabel(/Select all/).check();
      await (mode === 'bulk' ? page.getByRole('button', { name: /Release selected/ }) : approve).click();
      await expect(page.getByText('Good reasoning')).toBeVisible();
    }
    await expect(approve).toHaveCount(0);
    expect(writes).toHaveLength(['review', 'manual'].includes(mode) ? 2 : 1);
    if (held) {
      expect(writes[0].url.pathname).toContain('/review/release-selected');
      expect(writes[0].url.searchParams.get('student_id')).toBe('Student-101');
      expect(writes[0].body[0].answer_id).toBe('final');
    }
  });
}

for (const mode of ['manual', 'review', 'automatic', 'override', 'partial', 'approved-key']) {
  test(`student final results – ${mode}`, async ({ page, context }) => {
    const moduleId = 'm1';
    const token = `e30.${Buffer.from(JSON.stringify({ sub: 'student', role: 'student', module_id: moduleId, exp: 4102444800 })).toString('base64url')}.test`;
    await page.addInitScript(({ token, moduleId }) => {
      sessionStorage.setItem(`student_token:${moduleId}`, token);
      sessionStorage.setItem('student_token:active', token);
      sessionStorage.setItem('student_module_access', JSON.stringify({ moduleId, studentId: 'student', moduleName: 'Algebra' }));
    }, { token, moduleId });
    const answer = { selected_option_id: 'A' };
    const questions = Array.from({ length: mode === 'partial' ? 8 : 1 }, (_, i) => ({
      id: 'q' + (i + 1), type: 'mcq', text: 'Sum?', options: { A: 'Four', B: 'Five' }, points: 1,
    }));
    const feedback = {
      id: mode === 'manual' ? null : 'f1', question_id: 'q1', answer_id: 'a1', attempt: 2,
      generation_status: 'completed', released: true, student_answer: answer, points_possible: 1,
      teacher_grade: ['partial', 'override'].includes(mode) ? { feedback_text: 'Teacher override', points_awarded: 1 } : mode === 'manual' ? { feedback_text: 'Teacher comment', points_awarded: null } : null,
      correctness_score: mode === 'manual' ? null : mode === 'override' ? 17 : 100,
      criterion_scores: { accuracy: { score: 0.17, out_of: 1 } },
      explanation: mode === 'manual' ? '' : 'AI explanation',
    };
    const results = mode === 'approved-key' ? [
      { ...feedback, attempt: 1, id: null, explanation: '', correct_option: 'A', answer_key_only: true },
      { ...feedback, correct_option: 'A', teacher_approved: true, correctness_score: null },
    ] : [feedback];
    await context.route('**/*', route => {
      const { pathname, port } = new URL(route.request().url());
      if (!pathname.startsWith('/api/')) return port === '3100' ? route.continue() : route.abort();
      const data = {
        m1: { id: moduleId, name: 'Algebra', consent_required: false, assignment_config: { features: { multiple_attempts: { max_attempts: 2 } } } },
        questions,
        documents: [], conversations: [], feedback: mode === 'review' ? [] : results,
        'my-answers': questions.map(q => ({ question_id: q.id, answer, attempt: 2 })),
        'feedback-status': { attempt: 2, all_complete: true, feedback_ready: 1, total_questions: 1, feedback_pending: 0, questions: [] },
        'submission-status': { current_attempt: 2, max_attempts: 2, can_submit_again: false, submissions: [{ attempt: 1 }, { attempt: 2, questions_count: questions.length }] },
      };
      return route.fulfill({ json: data[pathname.split('/').pop()] ?? {} });
    });
    await page.goto('/student/module/m1?tab=feedback');
    await page.getByRole('tab', { name: /Feedback/ }).click();
    if (mode === 'partial') {
      for (const tab of ['Feedback', 'Progress']) {
        await page.getByRole('tab', { name: new RegExp(tab) }).click();
        const summary = page.getByRole('tabpanel', { name: new RegExp(tab) }).getByRole('region', { name: 'Attempt 2 results' });
        await expect(summary).toContainText('100% on graded work');
        await expect(summary).toContainText('1 of 8 graded · 7 pending');
        await expect(page.getByText(/Perfect!|all questions correct/)).toHaveCount(0);
      }
    } else if (mode === 'approved-key') {
      await expect(page.getByText('Correct answer', { exact: true })).toBeVisible();
      await expect(page.getByText('Teacher-approved feedback')).toBeVisible();
      await expect(page.getByText('AI explanation')).toBeVisible();
      await expect(page.getByRole('button', { name: /View score breakdown/ })).toHaveCount(0);
      await page.getByRole('button', { name: 'Attempt 1', exact: true }).click();
      await expect(page.getByText('AI explanation')).toHaveCount(0);
      await expect(page.getByText('Correct answer', { exact: true })).toBeVisible();
    } else if (mode === 'override') {
      await expect(page.getByText('Teacher override')).toBeVisible();
      await expect(page.getByText('17%')).toHaveCount(0);
      await expect(page.getByRole('button', { name: /View score breakdown/ })).toHaveCount(0);
    } else if (mode === 'review') {
      await expect(page.getByText('Final attempt results')).toBeVisible();
      await expect(page.getByText('AI explanation')).toHaveCount(0);
    } else if (mode === 'manual') {
      await expect(page.getByText('Teacher comment')).toBeVisible();
      await expect(page.getByText(/\/ 1 points/)).toHaveCount(0);
      await page.getByRole('tab', { name: /Progress/ }).click();
      await expect(page.getByText('Feedback Summary')).toHaveCount(0);
    } else {
      await expect(page.getByText('AI explanation')).toBeVisible();
    }
  });
}

test('teacher roster and attempt comparison include partial points', async ({ page, context }) => {
  const token = `e30.${Buffer.from(JSON.stringify({ sub: 'teacher', exp: 4102444800 })).toString('base64url')}.test`;
  await context.addCookies([{ name: 'token', value: token, url: 'http://127.0.0.1:3100' }]);
  await page.addInitScript(() => sessionStorage.setItem('user', JSON.stringify({ id: 'teacher', name: 'Test teacher', can_create_modules: true })));
  const questions = Array.from({ length: 8 }, (_, i) => ({
    id: 'q' + i, question_text: 'Question ' + i, question_type: 'short', points: 1,
  }));
  const answers = [1, 2].flatMap(attempt => questions.map(q => ({
    id: attempt + q.id, student_id: 'test-three', question_id: q.id, attempt,
    answer: 'Response', submitted_at: '2026-12-17T14:00:00Z',
  })));
  const feedback = answers.map(({ id, attempt, question_id }) => ({
    answer_id: id, attempt, question_id, points_possible: 1, generation_status: 'completed',
    points_earned: question_id === 'q0' ? 0.22 : Number(['q1', 'q2', 'q3'].slice(0, attempt === 1 ? 3 : 1).includes(question_id)),
  }));
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (!path.startsWith('/api/')) return url.port === '3100' ? route.continue() : route.abort();
    const json = path === '/api/modules' ? [{ id: 'm1', name: 'cs-01', teacher_id: 'teacher' }]
      : path.endsWith('/questions') ? questions
      : path.endsWith('/learning-memory') ? { entries: [] }
      : path.endsWith('/student-preview') ? feedback.map(row => ({ ...row, explanation: 'Visible feedback' }))
      : path.endsWith('/released') ? feedback
      : path.startsWith('/api/student-answers') ? answers : {};
    return route.fulfill({ json });
  });
  await page.goto('/dashboard/students/test-three?module=cs-01');
  await expect(page.getByRole('button', { name: /Attempt 2.*15.25%/i })).toBeVisible();
  await expect(page.getByText('1.22 / 8 points', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Attempt 1.*40.25%/i }).click();
  await expect(page.getByText('3.22 / 8 points', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Student view' }).click();
  const preview = page.getByRole('dialog');
  await expect(preview).toContainText('40.25%');
  await expect(preview).toContainText('Visible feedback');
  await page.goto('/dashboard/students?module=cs-01');
  await expect(page.getByRole('row').filter({ hasText: 'test-three' })).toContainText('15.25%');
});
