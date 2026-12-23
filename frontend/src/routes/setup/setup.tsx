import { type QueryClient, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { ChevronRight, CircleCheck, Landmark, TrendingUp, Watch } from 'lucide-react';
import {
  getHealthConnectionOptions,
  listConnectionsOptions,
} from '@/api/@tanstack/react-query.gen';
import { PageHeader } from '@/components/app-shell';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useConnections } from '@/routes/finance/use-connections';

/** Whether this person has nothing linked yet: where a first sign-in goes. */
export async function nothingLinked(queryClient: QueryClient): Promise<boolean> {
  try {
    const [connections, garmin] = await Promise.all([
      queryClient.fetchQuery(listConnectionsOptions()),
      queryClient.fetchQuery(getHealthConnectionOptions()),
    ]);
    return !garmin.linked && !connections.some((one) => one.status !== 'pending');
  } catch {
    return false;
  }
}

/** Three cards, each of them optional. */
export function SetupPage() {
  const connections = useConnections();
  const garmin = useQuery(getHealthConnectionOptions());
  // Until both are known, a card would say something is missing that isn't.
  if (connections.isPending || garmin.isPending) {
    return (
      <div className="max-w-xl">
        <PageHeader title="Set up" />
        <Skeleton className="h-56 w-full rounded-[18px]" />
      </div>
    );
  }
  const linked = connections.data?.filter((one) => one.status !== 'pending') ?? [];
  const banks = linked.filter((one) => one.provider === 'enable_banking').length;
  const broker = linked.some((one) => one.provider === 'trading212');
  const any = banks > 0 || broker || Boolean(garmin.data?.linked);
  return (
    <div className="max-w-xl">
      <PageHeader title="Set up" />
      <ul aria-label="What to link" className="space-y-2.5">
        <SetupCard
          to="/setup/banks"
          icon={Landmark}
          title="Banks"
          about="Accounts, spending and budgets"
          done={banks > 0 && (banks === 1 ? '1 bank linked' : `${banks} banks linked`)}
        />
        <SetupCard
          to="/setup/trading212"
          icon={TrendingUp}
          title="Trading 212"
          about="Investments and returns"
          done={broker && 'Linked'}
        />
        <SetupCard
          to="/setup/garmin"
          icon={Watch}
          title="Garmin"
          about="Training, sleep and recovery"
          done={Boolean(garmin.data?.linked) && 'Linked'}
        />
      </ul>
      <Button variant={any ? 'default' : 'ghost'} className="mt-4" asChild>
        <Link to="/">{any ? 'Done' : 'Not now'}</Link>
      </Button>
    </div>
  );
}

function SetupCard({
  to,
  icon: Icon,
  title,
  about,
  done,
}: {
  to: '/setup/banks' | '/setup/trading212' | '/setup/garmin';
  icon: typeof Landmark;
  title: string;
  about: string;
  done: string | false;
}) {
  return (
    <li>
      <Link
        to={to}
        className="flex min-h-11 items-center gap-3 rounded-[18px] bg-surface px-4 py-3.5 hover:bg-surface-2"
      >
        <span
          className="grid size-[34px] shrink-0 place-items-center rounded-full bg-surface-2"
          aria-hidden
        >
          <Icon className="size-4" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-medium">{title}</span>
          {done ? (
            <span className="flex items-center gap-1 text-[13px] text-good">
              <CircleCheck className="size-3.5" aria-hidden />
              {done}
            </span>
          ) : (
            <span className="block text-[13px] text-muted-foreground">{about}</span>
          )}
        </span>
        <ChevronRight className="size-4 text-muted-foreground" aria-hidden />
      </Link>
    </li>
  );
}
