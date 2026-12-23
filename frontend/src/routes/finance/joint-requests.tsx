import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Hourglass, Users } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import {
  agreeJointRequestMutation,
  declineJointRequestMutation,
  joinAccountMutation,
  listJointRequestsOptions,
} from '@/api/@tanstack/react-query.gen';
import type { JointRequestOut } from '@/api/types.gen';
import { Segmented } from '@/components/segmented';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { errorMessage } from '@/lib/errors';
import { CategoryPicker, categoryNames, useCategories } from './category-picker';

/** Accounts somebody else on the hub linked too, until both agree to share them or don't. */
export function JointRequests() {
  const requests = useQuery(listJointRequestsOptions());
  if (!requests.data?.length) return null;
  return (
    <ul className="mb-5 space-y-3" aria-label="Joint accounts to settle">
      {requests.data.map((request) => (
        <li key={request.id}>
          {request.step === 'waiting' ? (
            <p className="flex items-center gap-2.5 px-3 text-[13px] text-muted-foreground">
              <Hourglass className="size-4 shrink-0" aria-hidden />
              {request.account_name}: waiting for its other owner to confirm
            </p>
          ) : (
            <Question request={request} />
          )}
        </li>
      ))}
    </ul>
  );
}

function Question({ request }: { request: JointRequestOut }) {
  const queryClient = useQueryClient();
  const joining = request.step === 'join';
  const [isPot, setIsPot] = useState(true);
  const [category, setCategory] = useState<string | null>(null);
  const path = { request_id: request.id };
  // Joining changes every total, list and filter.
  const settled = { onSuccess: () => queryClient.invalidateQueries() };
  const agree = useMutation({ ...agreeJointRequestMutation(), ...settled });
  const join = useMutation({
    ...joinAccountMutation(),
    onSuccess: () => {
      queryClient.invalidateQueries();
      toast.success(`You share ${request.account_name} with ${request.person}.`);
    },
  });
  // The toast outlives this card, so its Undo can't be a mutation of the card's.
  const undo = () =>
    queryClient
      .getMutationCache()
      .build(queryClient, agreeJointRequestMutation())
      .execute({ path })
      .then(() => queryClient.invalidateQueries())
      .catch((error) => toast.error(errorMessage(error)));
  const decline = useMutation({
    ...declineJointRequestMutation(),
    onSuccess: () => {
      queryClient.invalidateQueries();
      toast.success(
        'Kept separate.',
        joining ? undefined : { action: { label: 'Share it after all', onClick: undo } },
      );
    },
  });
  const busy = agree.isPending || join.isPending || decline.isPending;
  const error = agree.error ?? join.error ?? decline.error;
  return (
    <Card className="gap-3 px-4 py-4">
      <div className="flex items-start gap-3">
        <Users className="mt-0.5 size-[18px] shrink-0 text-primary" aria-hidden />
        <div className="min-w-0">
          <h2 className="text-[15px] font-semibold">
            {joining
              ? `Share ${request.account_name} with ${request.person}?`
              : `${request.person} linked ${request.account_name} too`}
          </h2>
          <p className="text-[13px] text-muted-foreground">
            You'll both see its balance and whole history. Categories, notes and your other accounts
            stay private.
          </p>
        </div>
      </div>
      {joining && (
        <Counts
          name={request.account_name}
          isPot={isPot}
          categoryId={category}
          disabled={busy}
          onChange={(change) => {
            if (change.is_pot !== undefined) setIsPot(change.is_pot);
            if (change.pot_category_id !== undefined) setCategory(change.pot_category_id);
          }}
        />
      )}
      {error && (
        <p role="alert" className="text-[13px] text-destructive">
          {errorMessage(error)}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          disabled={busy}
          onClick={() =>
            joining
              ? join.mutate({
                  path,
                  body: { is_pot: isPot, pot_category_id: isPot ? category : null },
                })
              : agree.mutate({ path })
          }
        >
          {joining ? 'Share it' : `Share with ${request.person}`}
        </Button>
        <Button variant="outline" disabled={busy} onClick={() => decline.mutate({ path })}>
          Keep separate
        </Button>
      </div>
    </Card>
  );
}

/** How a joint account counts in its owner's totals: what they put in, or all of it. */
export function Counts({
  name,
  isPot,
  categoryId,
  disabled,
  onChange,
}: {
  name: string;
  isPot: boolean;
  categoryId: string | null;
  disabled: boolean;
  onChange: (change: { is_pot?: boolean; pot_category_id?: string | null }) => void;
}) {
  const names = categoryNames(useCategories().data);
  return (
    <span className="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
      <span
        title={
          isPot
            ? 'Money you move in is your spending; its balance and purchases stay out of your totals.'
            : 'Its balance and every purchase count in your totals.'
        }
      >
        Counts
      </span>
      <fieldset disabled={disabled} className="contents">
        <Segmented
          label={`What counts of ${name}`}
          value={isPot ? 'put-in' : 'full'}
          onChange={(value) => onChange({ is_pot: value === 'put-in' })}
          options={[
            { value: 'put-in', label: 'What I put in' },
            { value: 'full', label: 'In full' },
          ]}
        />
      </fieldset>
      {isPot && (
        <CategoryPicker
          kind="expense"
          noneLabel="Uncategorized"
          label={`Category of what I put into ${name}`}
          value={categoryId}
          disabled={disabled}
          onChange={(id) => onChange({ pot_category_id: id })}
          className="h-7 text-xs"
        >
          {categoryId ? (names.get(categoryId) ?? 'Unknown category') : 'Uncategorized'}
        </CategoryPicker>
      )}
    </span>
  );
}
