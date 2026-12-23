import { Link } from '@tanstack/react-router';
import { errorMessage } from '@/lib/errors';
import { syncState, useConnections } from '../finance/use-connections';

/** Only what's wrong: no bank linked, or one whose figures are out of date. Each balance says
 * itself when it was updated. */
export function SyncStatus() {
  const connections = useConnections();
  if (connections.isPending) return null;
  if (connections.isError) {
    return <p className="text-xs text-muted-foreground">{errorMessage(connections.error)}</p>;
  }
  const linked = connections.data.filter((connection) => connection.status !== 'pending');
  if (linked.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        No bank is linked yet.{' '}
        <Link to="/setup" className="underline underline-offset-4">
          Set up
        </Link>
      </p>
    );
  }
  const broken = linked.filter((connection) => syncState(connection).attention);
  if (broken.length === 0) return null;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
      <ul className="contents">
        {broken.map((connection) => (
          <li key={connection.id} className="flex items-center gap-1.5 text-destructive">
            <span aria-hidden className="size-1.5 rounded-full bg-destructive" />
            {connection.institution_name} {syncState(connection).text}
          </li>
        ))}
      </ul>
      <Link to="/finance/connections" className="tap-area font-semibold text-primary">
        Check bank connections
      </Link>
    </div>
  );
}
