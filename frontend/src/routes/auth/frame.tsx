import { KeyRound } from 'lucide-react';
import type { ReactNode } from 'react';

/** Sign-in and enrolment stand alone: no sidebar or tabs before the member is known. */
export function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center bg-background px-4 text-foreground">
      <div className="flex w-full max-w-sm flex-col items-center gap-4 rounded-[18px] bg-surface p-6 text-center">
        <span className="grid size-11 place-items-center rounded-full bg-surface-2" aria-hidden>
          <KeyRound className="size-5" />
        </span>
        <h1 className="text-xl font-bold tracking-[-0.02em]">{title}</h1>
        {children}
      </div>
    </main>
  );
}
