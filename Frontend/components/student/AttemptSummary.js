import { Brain } from 'lucide-react';

export default function AttemptSummary({ attempt, stats }) {
  const { submitted, graded, released, skipped, earned, possible, percentage } = stats;
  const scored = percentage != null;
  const remaining = submitted - (scored ? graded : released);
  const partial = remaining > 0 || skipped > 0;

  return (
    <section aria-label={`Attempt ${attempt} results`} className="flex flex-wrap items-center justify-between gap-5 rounded-xl border border-primary/30 bg-tertiary p-5 shadow-sm sm:p-6">
      <div className="flex items-center gap-3 sm:gap-4">
        <div className="flex size-11 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground sm:size-16">
          <Brain aria-hidden="true" className="size-6 sm:size-8" />
        </div>
        <div className="space-y-1">
          <h2 className="text-lg font-bold tracking-tight sm:text-2xl">Feedback for Attempt {attempt}</h2>
          <p className="text-sm text-tertiary-foreground">
            {scored ? `${graded} of ${submitted} graded` : `${released} of ${submitted} results available`}
            {remaining > 0 && ` · ${remaining} pending`}
            {skipped > 0 && ` · ${skipped} unanswered`}
          </p>
        </div>
      </div>
      {scored && (
        <div className="tabular-nums sm:text-right">
          <p className="text-sm font-medium">
            <strong className="text-3xl font-bold tracking-tight text-primary sm:text-4xl">{percentage}%</strong>
            {partial && ' on graded work'}
          </p>
          <p className="text-sm text-tertiary-foreground">{earned} / {possible} {possible === 1 ? 'point' : 'points'}</p>
        </div>
      )}
    </section>
  );
}
