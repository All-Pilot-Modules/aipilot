'use client';

import { useState } from 'react';
import Link from 'next/link';
import { ChevronDown, Search, X } from 'lucide-react';

const topics = [
  {
    id: 'grading',
    title: 'Grading & feedback',
    questions: [
      {
        title: 'How do I choose who grades the final attempt?',
        intro: 'Open Settings → Grading & feedback → Learning & final submission. Choose a mode in Step 2, then select Save module settings.',
        choices: [
          ['I grade it myself', 'The AI skips the final attempt. In Grading, select a student, enter points and optional feedback, then select Save Grade.'],
          ['AI drafts; I review and release', 'The draft stays private until you release it. In Grading, choose Approve As-Is or edit the draft and select Release to Student. Even if learning attempts show only correct answers, the final includes the feedback you approve.'],
          ['AI grades and releases automatically', 'Students see results when grading finishes. Choose what they see in Step 3.'],
        ],
      },
      {
        title: 'How many attempts should I allow?',
        intro: 'In Step 1, set Total attempts from 1 to 5. The last attempt is always the final submission. With one attempt, students go straight to the final. With three, they get two learning attempts and one final.',
      },
      {
        title: 'What do students see after a learning attempt?',
        intro: 'Choose the learning support in Step 1. The Student journey preview shows how your choices affect each attempt.',
        choices: [
          ['AI feedback', 'Students get explanations and hints for improving their answers.'],
          ['Correct answers', 'Students see the saved answer key without AI commentary. With automatic release, the key can appear before scoring finishes.'],
          ['AI feedback and correct answers', 'Students see both the explanation and the answer key.'],
          ['Wait until final submission', 'Students can keep working. Results from earlier attempts stay hidden until they submit their final attempt. Any required teacher review still applies.'],
        ],
      },
      {
        title: 'Can I show correct answers without showing scores?',
        intro: 'Yes. Choose Correct answers in Step 1, then turn off Show scores and correctness in Step 3. Save changes. Students can compare their work with the answer key without seeing points or correct and incorrect labels.',
        note: 'The score setting applies to learning attempts and final results, including teacher grades. Leave it on to show scores when they become available.',
      },
      {
        title: 'How do I approve several answers at once?',
        intro: 'Open Grading and select one student. Check the questions you want to release, or use Select all for every ready draft. Review any edits and choose Release selected. Unchecked drafts stay private.',
      },
      {
        title: 'Can I edit feedback after grading?',
        intro: 'Choose Edit grade and feedback, change your comment and select Update Grade. The saved points stay in place unless you change them. Students see the teacher grade without the old AI rubric.',
      },
      {
        title: 'Why can’t I select automatic release?',
        intro: 'Expand Review every attempt in Step 3. Turn off Require teacher release for all AI results, choose AI grades and releases automatically in Step 2, then save. To keep only the final private, choose the draft and review option instead.',
      },
    ],
  },
  {
    id: 'modules',
    title: 'Module setup',
    questions: [
      {
        title: 'How do I create a module and invite students?',
        intro: 'Create a teacher account or sign in, then open My Modules. Fill out New module and select Create Module. Add questions and reference answers, check the grading settings, then share the module access code with your students.',
        links: [['Sign up', '/sign-up'], ['My Modules', '/mymodules'], ['Module guide', '/user-manual/modules']],
      },
      {
        title: 'How do I prepare questions for AI grading?',
        intro: 'In Questions, check the correct options or reference answer and the points for each question. Use the rubric to describe what earns credit and how much each criterion counts.',
        links: [['Question guide', '/user-manual/questions'], ['Rubric guide', '/user-manual/rubric']],
      },
      {
        title: 'How do I enable extra practice?',
        intro: 'Open Settings → Attempts & practice. Turn on Mastery learning, review the practice settings and save. Practice is separate from the numbered test attempts.',
      },
      {
        title: 'Why is a student missing from Grading?',
        intro: 'Grading lists students who submitted their final attempt. A saved draft or a learning attempt won’t appear there. Check the student’s submission history in Students.',
        links: [['Student guide', '/user-manual/students'], ['Analytics guide', '/user-manual/analytics']],
      },
      {
        title: 'How do I export student answers and grades?',
        intro: 'Open Students → Export → Full module export. In the Excel workbook, open Full Report to compare the reference answer, student responses, AI feedback and grades across attempts. Filter Student ID to focus on one student.',
      },
    ],
  },
  {
    id: 'students',
    title: 'For students',
    questions: [
      {
        title: 'How do I join a module?',
        intro: 'Enter your Banner ID and the module access code from your instructor, then select Join Module. If the code doesn’t work, confirm the code and module with your instructor.',
        links: [['Join a module', '/join']],
      },
      {
        title: 'How do I submit my answers and try again?',
        intro: 'Open Test and answer the questions. Saved means your draft is stored. Select Submit Attempt to turn it in. If you have another attempt left, return to Test to start it.',
      },
      {
        title: 'Where can I see my grade and feedback?',
        intro: 'Open Feedback in your module. Select an attempt to see its released results. If your instructor chose to hide scores, you may see comments or an answer key without points.',
      },
      {
        title: 'Why am I still waiting for results?',
        intro: 'Check that you submitted the attempt. Your instructor may hold earlier results until the final submission, review an AI draft or grade your work manually. If classmates have received results and you’re still waiting, tell your instructor which module and attempt you submitted.',
      },
    ],
  },
];

const linkStyle = 'font-medium underline underline-offset-4 decoration-foreground/40 hover:decoration-foreground';

export default function HelpPage() {
  const [search, setSearch] = useState('');
  const query = search.trim().toLowerCase();
  const results = topics.map(topic => ({
    ...topic,
    questions: topic.questions.filter(({ title, intro, choices, note }) => {
      const text = [topic.title, title, intro, ...(choices || []).flat(), note].join(' ').toLowerCase();
      return query.split(/\s+/).every(word => text.includes(word));
    }),
  })).filter(topic => topic.questions.length);
  const count = results.reduce((sum, topic) => sum + topic.questions.length, 0);

  return (
    <main className="mx-auto max-w-5xl px-5 py-10 text-foreground sm:px-8 md:py-16">
      <div className="flex flex-col gap-6 border-b border-border pb-8 md:flex-row md:items-center md:justify-between">
        <h1 className="text-4xl font-semibold tracking-tight">Help center</h1>
        <div role="search" className="flex items-center gap-3 rounded-lg border border-foreground/30 px-3 focus-within:ring-2 focus-within:ring-foreground md:w-96">
          <Search aria-hidden="true" size={18} className="shrink-0" />
          <input
            aria-label="Search help"
            placeholder="Search help"
            className="h-12 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
            value={search}
            onChange={event => setSearch(event.target.value)}
            onKeyDown={event => { if (event.key === 'Escape') setSearch(''); }}
          />
          {search && <button type="button" aria-label="Clear search" onClick={() => setSearch('')} className="-mr-3 grid size-11 place-items-center">
            <X aria-hidden="true" size={18} />
          </button>}
        </div>
      </div>

      <div className="grid gap-8 pt-6 md:grid-cols-[13rem_minmax(0,1fr)] md:gap-12 md:pt-10">
        <aside className="self-start md:sticky md:top-24">
          <nav aria-label="Help topics" className="flex flex-wrap gap-x-5 md:flex-col md:items-start">
            {topics.map(topic => (
              <a key={topic.id} href={`#${topic.id}`} onClick={() => setSearch('')}
                className="flex min-h-11 items-center font-medium underline-offset-4 hover:underline">
                {topic.title}
              </a>
            ))}
          </nav>
          <div className="mt-6 hidden border-t border-border pt-6 md:block">
            <Link href="/user-manual" className={linkStyle}>User manual</Link>
          </div>
        </aside>

        <div className="min-w-0">
          <p role="status" className={query ? 'mb-6 text-muted-foreground' : 'sr-only'}>
            {query && (count ? `${count} matching ${count === 1 ? 'question' : 'questions'}` : 'No questions found. Try “scores”, “attempts” or “join”.')}
          </p>
          <div className="space-y-12">
            {results.map(topic => (
              <section key={topic.id} id={topic.id} aria-labelledby={`${topic.id}-title`} className="scroll-mt-24">
                <h2 id={`${topic.id}-title`} className="mb-3 text-2xl font-semibold tracking-tight">{topic.title}</h2>
                {topic.questions.map(item => (
                  <details key={item.title} className="group border-b border-border"
                    open={!!query || item === topics[0].questions[0]}>
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-5 py-5 text-base font-medium leading-6 hover:underline hover:underline-offset-4 [&::-webkit-details-marker]:hidden">
                      {item.title}
                      <ChevronDown aria-hidden="true" className="size-5 shrink-0 group-open:rotate-180" />
                    </summary>
                    <div className="max-w-prose space-y-5 pb-6 leading-relaxed text-foreground/80">
                      <p>{item.intro}</p>
                      {item.choices && <dl className="space-y-4 border-l-2 border-border pl-5">
                        {item.choices.map(([name, description]) => (
                          <div key={name}>
                            <dt className="font-medium text-foreground">{name}</dt>
                            <dd>{description}</dd>
                          </div>
                        ))}
                      </dl>}
                      {item.note && <p>{item.note}</p>}
                      {item.links && <div className="flex flex-wrap gap-x-6 gap-y-3">
                        {item.links.map(([label, href]) => <Link key={href} href={href} className={linkStyle}>{label}</Link>)}
                      </div>}
                    </div>
                  </details>
                ))}
              </section>
            ))}
          </div>
          <footer className="mt-12 flex flex-wrap items-center gap-x-6 gap-y-4">
            <span>Still need help?</span>
            <Link href="/contact" className={linkStyle}>Contact support</Link>
            <Link href="/user-manual" className={`md:hidden ${linkStyle}`}>User manual</Link>
          </footer>
        </div>
      </div>
      <nav aria-label="Site links" className="mt-12 flex flex-wrap gap-x-6 border-t border-border pt-4 text-sm text-muted-foreground">
        {Object.entries({ Home: '/', About: '/about', Privacy: '/privacy', Terms: '/terms', 'Research lab': 'https://brockportsigai.org' }).map(([label, href]) => (
          <Link key={href} href={href} className="flex min-h-11 items-center hover:underline">{label}</Link>
        ))}
      </nav>
    </main>
  );
}
