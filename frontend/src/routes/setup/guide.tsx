import { Link } from '@tanstack/react-router';
import { ArrowLeft, CircleCheck, LoaderCircle } from 'lucide-react';
import type { ReactNode } from 'react';
import { PageHeader } from '@/components/app-shell';
import { Button } from '@/components/ui/button';

/** A provider's guide: numbered steps, some done on the provider's own site. */
export function Guide({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="max-w-xl">
      <PageHeader title={title} />
      <ol className="space-y-3">{children}</ol>
      <Button variant="ghost" className="mt-4" asChild>
        <Link to="/setup">
          <ArrowLeft aria-hidden />
          Set up
        </Link>
      </Button>
    </div>
  );
}

export function Step({
  number,
  title,
  children,
}: {
  number: number;
  title: string;
  children?: ReactNode;
}) {
  return (
    <li className="flex gap-3 rounded-[18px] bg-surface p-4">
      <span
        className="grid size-7 shrink-0 place-items-center rounded-full bg-surface-2 text-[13px] font-semibold tabular-nums"
        aria-hidden
      >
        {number}
      </span>
      <div className="min-w-0 flex-1 space-y-2.5 text-sm">
        <h2 className="pt-0.5 text-[15px] font-semibold">{title}</h2>
        {children}
      </div>
    </li>
  );
}

/** What to pick or fill in on the provider's site, named as it is there. */
export function Fields({ items }: { items: [name: string, value: ReactNode][] }) {
  return (
    <dl className="divide-y">
      {items.map(([name, value]) => (
        <div key={name} className="py-2 first:pt-0 last:pb-0">
          <dt className="text-[13px] text-muted-foreground">{name}</dt>
          <dd className="min-w-0">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function External({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="tap-area inline-block font-medium text-primary underline underline-offset-4"
    >
      {children}
    </a>
  );
}

export function Done({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2">
      <CircleCheck className="size-4 shrink-0 text-good" aria-hidden />
      {children}
    </p>
  );
}

export function Working({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="flex items-center gap-2 text-muted-foreground">
      <LoaderCircle className="size-4 shrink-0 animate-spin" aria-hidden />
      {children}
    </p>
  );
}
