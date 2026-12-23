import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { KeyRound } from 'lucide-react';
import { getBankAppOptions } from '@/api/@tanstack/react-query.gen';
import { Button } from '@/components/ui/button';
import { formatRelative } from '@/lib/format';

export function useBankApp() {
  return useQuery(getBankAppOptions());
}

/** The person's own Enable Banking key: whether there is one, and the way to change it. */
export function BankKeyRow() {
  const app = useBankApp();
  if (!app.data) return null;
  const { app_id: appId, saved_at: savedAt } = app.data;
  return (
    <div className="mt-4 flex min-h-11 max-w-xl items-center gap-3 rounded-[18px] bg-surface px-4 py-2.5">
      <span
        className="grid size-[34px] shrink-0 place-items-center rounded-full bg-surface-2"
        aria-hidden
      >
        <KeyRound className="size-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-medium">Enable Banking key</span>
        <span className="block text-[13px] text-muted-foreground">
          {appId && savedAt ? `Saved ${formatRelative(savedAt)}` : 'None yet: banks need one'}
        </span>
      </span>
      <Button variant="ghost" asChild>
        <Link to="/setup/banks">{appId ? 'Change' : 'Add'}</Link>
      </Button>
    </div>
  );
}
