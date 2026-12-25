import { type FormEvent, useState } from 'react';
import type { SplitGroupOut } from '@/api/types.gen';
import { Chip, nameStyle } from '@/components/category-chip';
import { ConfirmButton } from '@/components/confirm-button';
import { DetailSheet } from '@/components/detail-sheet';
import { Pill } from '@/components/pills';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { SectionTitle } from '../spending/parts';
import { ListPanel, rowClass } from '../transaction-rows';
import { NewPerson, ShareRow, Stepper } from './split-editor';
import { useSplitEdits, useSplits } from './use-splits';

/** Everybody has the same number of parts, the user too. */
export const isEven = (group: SplitGroupOut) =>
  group.members.every((member) => member.parts === group.own_parts);

/** "You, Ana, Rui", with the parts when they aren't even: "You 2, Ana 1". */
function whoIsIn(group: SplitGroupOut): string {
  const all = [{ name: 'You', parts: group.own_parts }, ...group.members];
  const even = isEven(group);
  return all.map((one) => (even ? one.name : `${one.name} ${one.parts}`)).join(', ');
}

/** The saved groups; a row opens one to change it. */
export function Groups({ groups }: { groups: SplitGroupOut[] }) {
  const [open, setOpen] = useState<SplitGroupOut | 'new' | null>(null);
  return (
    <section aria-label="Groups">
      <SectionTitle
        action={
          <button
            type="button"
            className="tap-area [--tap-x:8px] [--tap-y:14px]"
            onClick={() => setOpen('new')}
          >
            New group
          </button>
        }
      >
        Groups
      </SectionTitle>
      {groups.length > 0 && (
        <ListPanel>
          <ul>
            {groups.map((group) => (
              <li key={group.id}>
                <button type="button" className={rowClass} onClick={() => setOpen(group)}>
                  <Chip style={nameStyle(group.name)} letter={group.name} />
                  <span className="min-w-0">
                    <span className="block truncate text-[15px] font-semibold">{group.name}</span>
                    <span className="block truncate text-[13px] text-muted-foreground">
                      {whoIsIn(group)}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </ListPanel>
      )}
      {open && (
        <GroupSheet group={open === 'new' ? undefined : open} onClose={() => setOpen(null)} />
      )}
    </section>
  );
}

function GroupSheet({ group, onClose }: { group?: SplitGroupOut; onClose: () => void }) {
  const splits = useSplits();
  const { addGroup, updateGroup, deleteGroup } = useSplitEdits();
  const [name, setName] = useState(group?.name ?? '');
  const [ownParts, setOwnParts] = useState(group?.own_parts ?? 1);
  const [members, setMembers] = useState(
    () => group?.members.map(({ person_id, parts }) => ({ person_id, parts })) ?? [],
  );
  const people = (splits.data?.people ?? []).filter((one) => !one.archived);
  const names = new Map(people.map((one) => [one.id, one.name]));
  const inIt = new Set(members.map((member) => member.person_id));
  const busy = addGroup.isPending || updateGroup.isPending || deleteGroup.isPending;
  const join = (person_id: string) => setMembers((now) => [...now, { person_id, parts: 1 }]);
  const save = (event: FormEvent) => {
    event.preventDefault();
    const body = { name: name.trim(), own_parts: ownParts, members };
    const done = { onSuccess: onClose };
    if (group) updateGroup.mutate({ path: { group_id: group.id }, body }, done);
    else addGroup.mutate({ body }, done);
  };
  return (
    <DetailSheet
      open
      title={group?.name ?? 'New group'}
      description="A shortcut for splitting"
      onClose={onClose}
    >
      <section aria-label="People" className="flex flex-wrap gap-2">
        {people.map((one) => (
          <Pill
            key={one.id}
            on={inIt.has(one.id)}
            aria-pressed={inIt.has(one.id)}
            onClick={() =>
              inIt.has(one.id)
                ? setMembers((now) => now.filter((member) => member.person_id !== one.id))
                : join(one.id)
            }
          >
            {one.name}
          </Pill>
        ))}
        {splits.isSuccess && <NewPerson start={people.length === 0} onAdded={join} />}
      </section>
      <form onSubmit={save} className="space-y-4">
        {members.length > 0 && (
          <div>
            <h3 className="mb-1.5 text-[13px] font-[650] text-muted-foreground">Parts</h3>
            <ul className="space-y-1 rounded-2xl bg-surface px-3.5 py-1.5">
              <ShareRow name="You">
                <Stepper name="you" value={ownParts} min={0} onChange={setOwnParts} />
              </ShareRow>
              {members.map((member) => {
                const who = names.get(member.person_id) ?? '…';
                return (
                  <ShareRow key={member.person_id} name={who}>
                    <Stepper
                      name={who}
                      value={member.parts}
                      min={1}
                      onChange={(parts) =>
                        setMembers((now) =>
                          now.map((one) =>
                            one.person_id === member.person_id ? { ...one, parts } : one,
                          ),
                        )
                      }
                    />
                  </ShareRow>
                );
              })}
            </ul>
          </div>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="group-name">Group name</Label>
          <Input
            id="group-name"
            maxLength={60}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="flex gap-2">
          <Button type="submit" disabled={busy || !name.trim() || members.length === 0}>
            Save
          </Button>
          {group && (
            <ConfirmButton
              label="Delete"
              question="Delete it?"
              className="ml-auto"
              disabled={busy}
              onConfirm={() =>
                deleteGroup.mutate({ path: { group_id: group.id } }, { onSuccess: onClose })
              }
            />
          )}
        </div>
      </form>
    </DetailSheet>
  );
}
