import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import {
  deleteAccountMutation,
  listAccountsQueryKey,
  orderAccountsMutation,
  updateAccountMutation,
} from '@/api/@tanstack/react-query.gen';
import { deleteAccount } from '@/api/sdk.gen';
import type { AccountDeleteBlocked, AccountOut, AccountUpdate } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Chip, nameStyle } from '@/components/category-chip';
import { DetailSheet, Facts } from '@/components/detail-sheet';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { Switch } from '@/components/ui/switch';
import { errorMessage } from '@/lib/errors';
import { formatMoney, formatRelative } from '@/lib/format';
import { accountTotals, BALANCE_LABELS, countsInTotal } from './balances';
import { CategoryPicker, categoryNames, useCategories } from './category-picker';
import { Counts, JointRequests } from './joint-requests';
import { MoneyRow } from './money-row';
import { NetWorth } from './net-worth';
import { SectionTitle } from './spending/parts';
import { ListPanel } from './transaction-rows';
import { useAccounts } from './use-accounts';

const POT_NOTE =
  "An account you share and don't count as yours. What you move into it is spending in its category; its own spending and balance stay out of your totals.";

export function AccountsPage() {
  const queryClient = useQueryClient();
  const accounts = useAccounts();
  const update = useMutation({
    ...updateAccountMutation(),
    // An account's settings show everywhere: net worth, upcoming payments, filters.
    onSuccess: () => queryClient.invalidateQueries(),
  });
  const order = useMutation({
    ...orderAccountsMutation(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: listAccountsQueryKey() }),
    onError: (error) => toast.error(errorMessage(error)),
  });
  const banks = accounts.listed.filter((account) => !account.is_investment);
  const investments = accounts.listed.filter((account) => account.is_investment);
  /** One place up in its group; the first bank account is the main one, which Overview opens on. */
  const moveUp = (group: AccountOut[], account: AccountOut) => {
    const above = group[group.indexOf(account) - 1];
    if (!above) return;
    const ids = accounts.listed.map((other) => other.id).filter((id) => id !== account.id);
    ids.splice(ids.indexOf(above.id), 0, account.id);
    order.mutate({ body: { account_ids: ids } });
  };
  const [openId, setOpenId] = useState<string | null>(null);
  const opened = accounts.listed.find((account) => account.id === openId);
  const group = opened?.is_investment ? investments : banks;
  const [renaming, setRenaming] = useState<AccountOut | null>(null);
  const [hiding, setHiding] = useState<AccountOut | null>(null);
  const [deleting, setDeleting] = useState<AccountOut | null>(null);

  const change = (account: AccountOut, body: AccountUpdate) =>
    update.mutate({ path: { account_id: account.id }, body });

  return (
    <>
      <PageHeader
        title="Accounts"
        actions={
          <Button size="icon" variant="secondary" asChild>
            <Link to="/finance/connections" aria-label="Bank connections">
              <Plus aria-hidden />
            </Link>
          </Button>
        }
      />
      <div className="max-w-3xl">
        <JointRequests />
        <NetWorth />
        {accounts.isPending && <Skeleton className="h-48 w-full" />}
        {accounts.isError && (
          <Alert variant="destructive">
            <AlertTitle>Couldn't load accounts</AlertTitle>
            <AlertDescription>{errorMessage(accounts.error)}</AlertDescription>
          </Alert>
        )}
        {update.isError && (
          <Alert variant="destructive" className="mb-4">
            <AlertTitle>Couldn't save the change</AlertTitle>
            <AlertDescription>{errorMessage(update.error)}</AlertDescription>
          </Alert>
        )}
        {accounts.data?.length === 0 && (
          <Card className="max-w-xl">
            <CardHeader>
              <CardTitle>No accounts yet</CardTitle>
              <CardDescription>Accounts appear here once you link a bank.</CardDescription>
            </CardHeader>
            <CardFooter>
              <Button asChild>
                <Link to="/finance/connections">Link a bank</Link>
              </Button>
            </CardFooter>
          </Card>
        )}
        <AccountGroup title="Banks" accounts={banks} onOpen={setOpenId} />
        <AccountGroup title="Investments" accounts={investments} onOpen={setOpenId} />
        <AccountSheet
          account={opened}
          position={opened ? group.indexOf(opened) : 0}
          disabled={update.isPending || order.isPending}
          onClose={() => setOpenId(null)}
          onChange={change}
          onMoveUp={(account) => moveUp(group, account)}
          onRename={(account) => {
            setOpenId(null);
            setRenaming(account);
          }}
          onHide={(account) => {
            setOpenId(null);
            setHiding(account);
          }}
        />
        <HiddenAccounts
          accounts={accounts.hidden}
          disabled={update.isPending}
          onUnhide={(account) => change(account, { hidden: false })}
          onDelete={setDeleting}
        />
      </div>
      <RenameDialog
        account={renaming}
        onClose={() => setRenaming(null)}
        onSave={(account, name) => {
          change(account, { display_name: name });
          setRenaming(null);
        }}
      />
      <HideDialog
        account={hiding}
        onClose={() => setHiding(null)}
        onHide={(account) => {
          change(account, { hidden: true });
          setHiding(null);
        }}
      />
      <DeleteDialog key={deleting?.id} account={deleting} onClose={() => setDeleting(null)} />
    </>
  );
}

/** The accounts of one kind, with what the ones that count add up to. */
function AccountGroup({
  title,
  accounts,
  onOpen,
}: {
  title: string;
  accounts: AccountOut[];
  onOpen: (id: string) => void;
}) {
  if (accounts.length === 0) return null;
  return (
    <section aria-label={title}>
      <SectionTitle
        action={
          <span className="text-muted-foreground tabular-nums">
            {accountTotals(accounts)
              .map(([currency, amount]) => formatMoney(amount, currency))
              .join(' · ')}
          </span>
        }
      >
        {title}
      </SectionTitle>
      <ListPanel>
        <ul>
          {accounts.map((account) => (
            <li key={account.id}>
              <MoneyRow
                chip={
                  <Chip
                    style={nameStyle(account.institution_name)}
                    letter={account.institution_name}
                  />
                }
                title={account.name}
                sub={
                  account.shared_with.length > 0
                    ? `${account.institution_name} · with ${account.shared_with.join(' and ')}`
                    : account.institution_name
                }
                value={
                  account.balance
                    ? formatMoney(account.balance.amount, account.balance.currency)
                    : '—'
                }
                note={
                  account.balance
                    ? countsInTotal(account)
                      ? undefined
                      : 'Not in totals'
                    : 'Not synced'
                }
                onClick={() => onOpen(account.id)}
              />
            </li>
          ))}
        </ul>
      </ListPanel>
    </section>
  );
}

/** One account's balance, what counts of it, and its place in the list. */
function AccountSheet({
  account,
  position,
  disabled,
  onClose,
  onChange,
  onMoveUp,
  onRename,
  onHide,
}: {
  account: AccountOut | undefined;
  position: number; // in its group; 0 is the first
  disabled: boolean;
  onClose: () => void;
  onChange: (account: AccountOut, body: AccountUpdate) => void;
  onMoveUp: (account: AccountOut) => void;
  onRename: (account: AccountOut) => void;
  onHide: (account: AccountOut) => void;
}) {
  const names = categoryNames(useCategories().data);
  const shared = account !== undefined && account.shared_with.length > 0;
  return (
    <DetailSheet
      open={account !== undefined}
      title={account?.name}
      description={
        account &&
        (shared
          ? `${account.institution_name} · with ${account.shared_with.join(' and ')}`
          : account.institution_name)
      }
      onClose={onClose}
    >
      {account && (
        <>
          <Facts
            items={[
              [
                account.balance
                  ? `Balance, ${BALANCE_LABELS[account.balance.balance_type] ?? account.balance.balance_type}`
                  : 'Balance',
                account.balance
                  ? formatMoney(account.balance.amount, account.balance.currency)
                  : 'Not synced',
              ],
              ['Updated', account.balance ? formatRelative(account.balance.fetched_at) : null],
              ['IBAN', account.iban_masked],
            ]}
          />
          <div className="space-y-4">
            {!(account.is_pot && shared) && (
              <Toggle
                label="In net worth"
                aria-label={`Count ${account.name} in net worth`}
                checked={account.include_in_net_worth}
                disabled={disabled}
                onChange={(checked) => onChange(account, { include_in_net_worth: checked })}
              />
            )}
            {shared ? (
              <Counts
                name={account.name}
                isPot={account.is_pot}
                categoryId={account.pot_category_id}
                disabled={disabled}
                onChange={(body) => onChange(account, body)}
              />
            ) : (
              <Toggle
                label="Shared pot"
                title={POT_NOTE}
                aria-label={`${account.name} is a shared pot`}
                checked={account.is_pot}
                disabled={disabled}
                onChange={(checked) => onChange(account, { is_pot: checked })}
              />
            )}
            {account.is_pot && !shared && (
              <div className="flex items-center justify-between gap-3">
                What you put in
                <CategoryPicker
                  kind="expense"
                  noneLabel="Uncategorized"
                  value={account.pot_category_id}
                  disabled={disabled}
                  onChange={(categoryId) => onChange(account, { pot_category_id: categoryId })}
                >
                  {account.pot_category_id
                    ? (names.get(account.pot_category_id) ?? 'Unknown category')
                    : 'Uncategorized'}
                </CategoryPicker>
              </div>
            )}
          </div>
          <div className="grid gap-2">
            {position > 0 && (
              <Button variant="secondary" disabled={disabled} onClick={() => onMoveUp(account)}>
                {position === 1 && !account.is_investment ? 'Make main' : 'Move up'}
              </Button>
            )}
            <Button variant="secondary" onClick={() => onRename(account)}>
              Rename
            </Button>
            <Button variant="secondary" onClick={() => onHide(account)}>
              Hide
            </Button>
          </div>
        </>
      )}
    </DetailSheet>
  );
}

/** A joint account isn't yours alone to delete: you leave it, and the other owner keeps it. */
function removal(account: AccountOut) {
  return account.shared_with.length > 0 ? 'Leave' : 'Delete';
}

/** Retired accounts, collapsed: bring one back or delete it for good. */
function HiddenAccounts({
  accounts,
  disabled,
  onUnhide,
  onDelete,
}: {
  accounts: AccountOut[];
  disabled: boolean;
  onUnhide: (account: AccountOut) => void;
  onDelete: (account: AccountOut) => void;
}) {
  const [open, setOpen] = useState(false);
  if (accounts.length === 0) return null;
  return (
    <section className="mt-8 space-y-2">
      <Button variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown /> : <ChevronRight />}
        Hidden accounts ({accounts.length})
      </Button>
      {open && (
        <>
          <p className="text-sm text-muted-foreground">
            Left out of account lists, net worth and the sync. Their past transactions still count
            in spending and budgets.
          </p>
          <ListPanel>
            <ul>
              {accounts.map((account) => (
                <li
                  key={account.id}
                  className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-2.5"
                >
                  <span className="min-w-0">
                    <span className="block truncate text-[15px] font-semibold">{account.name}</span>
                    <span className="block text-[13px] text-muted-foreground tabular-nums">
                      {account.institution_name} · {account.transaction_count}{' '}
                      {account.transaction_count === 1 ? 'transaction' : 'transactions'}
                      {account.hidden_at && ` · hidden ${formatRelative(account.hidden_at)}`}
                    </span>
                  </span>
                  <span className="flex gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      aria-label={`Unhide ${account.name}`}
                      disabled={disabled}
                      onClick={() => onUnhide(account)}
                    >
                      Unhide
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-destructive"
                      aria-label={`${removal(account)} ${account.name}`}
                      onClick={() => onDelete(account)}
                    >
                      {removal(account)}
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          </ListPanel>
        </>
      )}
    </section>
  );
}

function RenameDialog({
  account,
  onClose,
  onSave,
}: {
  account: AccountOut | null;
  onClose: () => void;
  onSave: (account: AccountOut, name: string) => void;
}) {
  return (
    <Dialog open={account !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        {account && (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              const name = new FormData(event.currentTarget).get('name');
              onSave(account, typeof name === 'string' ? name : '');
            }}
          >
            <DialogHeader>
              <DialogTitle>Rename account</DialogTitle>
            </DialogHeader>
            <div className="space-y-2">
              <Label htmlFor="account-name">Name</Label>
              <Input id="account-name" name="name" defaultValue={account.name} maxLength={100} />
              <p className="text-xs text-muted-foreground">Leave empty to use the bank's name.</p>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit">Save</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

function HideDialog({
  account,
  onClose,
  onHide,
}: {
  account: AccountOut | null;
  onClose: () => void;
  onHide: (account: AccountOut) => void;
}) {
  return (
    <Dialog open={account !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Hide {account?.name}?</DialogTitle>
          <DialogDescription>
            It leaves account lists, net worth and the sync. Its past transactions still count in
            spending and budgets. You can unhide it later.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => account && onHide(account)}>Hide account</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Deleting takes the account's history with it. With transactions, the dialog states what
 * goes (the API answers a delete without confirmation with the counts) and asks for the
 * account's name.
 */
function DeleteDialog({ account, onClose }: { account: AccountOut | null; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [typed, setTyped] = useState('');
  const [blocked, setBlocked] = useState<AccountDeleteBlocked | null>(null);
  const remove = useMutation({
    ...deleteAccountMutation(),
    onSuccess: () => {
      queryClient.invalidateQueries();
      toast.success(others ? `You left ${account?.name}.` : `Deleted ${account?.name}.`);
      onClose();
    },
  });
  const count = account?.transaction_count ?? 0;
  const others = account?.shared_with.join(' and ');

  useEffect(() => {
    if (!account || account.transaction_count === 0) return;
    let current = true;
    deleteAccount({ path: { account_id: account.id } }).then(({ error }) => {
      if (current && error && 'transfer_count' in error) setBlocked(error);
    });
    return () => {
      current = false;
    };
  }, [account]);

  const ready = count === 0 || typed.trim() === account?.name;
  return (
    <Dialog open={account !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {account && (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              if (ready)
                remove.mutate({ path: { account_id: account.id }, query: { confirm: true } });
            }}
          >
            <DialogHeader>
              <DialogTitle>
                {removal(account)} {account.name}?
              </DialogTitle>
              <DialogDescription>
                {others
                  ? `You stop seeing it, and your categories, notes and tags on it go. It stays with ${others}.`
                  : count === 0
                    ? 'It has no transactions.'
                    : `Its ${count} ${count === 1 ? 'transaction goes' : 'transactions go'} with it, with their categories, notes and tags.`}
              </DialogDescription>
            </DialogHeader>
            {count > 0 && <TransfersLine blocked={blocked} />}
            <p className="text-sm text-muted-foreground">
              If the bank still offers this account, linking the bank again brings it back. To keep
              it out for good, leave it hidden instead.
            </p>
            {count > 0 && (
              <div className="space-y-2">
                <Label htmlFor="delete-account-name">Type “{account.name}” to confirm</Label>
                <Input
                  id="delete-account-name"
                  autoComplete="off"
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                />
              </div>
            )}
            {remove.isError && (
              <Alert variant="destructive">
                <AlertDescription>{errorMessage(remove.error)}</AlertDescription>
              </Alert>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" variant="destructive" disabled={!ready || remove.isPending}>
                {others ? 'Leave account' : 'Delete account'}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

function TransfersLine({ blocked }: { blocked: AccountDeleteBlocked | null }) {
  if (blocked === null) {
    return <p className="text-sm text-muted-foreground">Counting its transfers…</p>;
  }
  const transfers = blocked.transfer_count;
  if (transfers === 0) return null;
  return (
    <p className="text-sm">
      {transfers === 1
        ? '1 transfer with your other accounts stays marked as a transfer on their side'
        : `${transfers} transfers with your other accounts stay marked as transfers on their side`}
      , so spending and income don't change.
    </p>
  );
}

/** A labelled switch in an account's settings line. */
function Toggle({
  label,
  title,
  checked,
  disabled,
  onChange,
  'aria-label': ariaLabel,
}: {
  label: string;
  title?: string;
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
  'aria-label': string;
}) {
  return (
    <span className="flex items-center justify-between gap-3" title={title}>
      {label}
      <Switch
        aria-label={ariaLabel}
        checked={checked}
        disabled={disabled}
        onCheckedChange={onChange}
      />
    </span>
  );
}
