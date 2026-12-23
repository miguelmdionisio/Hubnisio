import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Ellipsis, Plus } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import {
  addPersonMutation,
  listPeopleOptions,
  listPeopleQueryKey,
  makePersonLinkMutation,
  removePersonMutation,
} from '@/api/@tanstack/react-query.gen';
import type { LinkOut, PersonOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Button } from '@/components/ui/button';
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
import { errorMessage } from '@/lib/errors';
import { formatRelative } from '@/lib/format';
import { QueryView } from '../overview/panel';

type Link = LinkOut & { name: string };

/** Who uses this hub, for its administrator: names and sign-ins, never anyone's data. */
export function PeoplePage() {
  const people = useQuery(listPeopleOptions());
  const [adding, setAdding] = useState(false);
  const [chosen, setChosen] = useState<PersonOut | null>(null);
  const [link, setLink] = useState<Link | null>(null);
  return (
    <>
      <PageHeader
        title="People"
        actions={
          <Button onClick={() => setAdding(true)}>
            <Plus aria-hidden />
            Add
          </Button>
        }
      />
      <div className="max-w-xl">
        <QueryView query={people} skeleton="h-24 rounded-[18px]">
          {(data) => (
            <ul aria-label="People" className="rounded-[18px] bg-surface p-1.5">
              {data.map((person) => (
                <Person key={person.id} person={person} onChoose={() => setChosen(person)} />
              ))}
            </ul>
          )}
        </QueryView>
      </div>
      <AddDialog
        open={adding}
        onClose={() => setAdding(false)}
        onAdded={(added) => {
          setAdding(false);
          setLink(added);
        }}
      />
      <PersonDialog
        key={chosen?.id}
        person={chosen}
        onClose={() => setChosen(null)}
        onLink={(made) => {
          setChosen(null);
          setLink(made);
        }}
      />
      <LinkDialog link={link} onClose={() => setLink(null)} />
    </>
  );
}

function signIn(person: PersonOut): string {
  if (person.last_sign_in) return `Last sign-in ${formatRelative(person.last_sign_in)}`;
  return person.link_expires_at
    ? `Not signed in yet; link works until ${until(person.link_expires_at)}`
    : 'Not signed in yet; needs a new link';
}

/** "14:05", or "Thu 14:05" when that isn't today. */
function until(isoDateTime: string): string {
  const at = new Date(isoDateTime);
  const today = at.toDateString() === new Date().toDateString();
  return new Intl.DateTimeFormat('en-GB', {
    ...(today ? {} : { weekday: 'short' }),
    hour: '2-digit',
    minute: '2-digit',
  }).format(at);
}

function Person({ person, onChoose }: { person: PersonOut; onChoose: () => void }) {
  return (
    <li className="flex min-h-11 items-center gap-3 px-3 py-2.5">
      <span
        className="grid size-[34px] shrink-0 place-items-center rounded-full bg-surface-2 text-sm font-semibold uppercase"
        aria-hidden
      >
        {[...person.name][0]}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium">
          {person.name}
          {person.is_you && <span className="font-normal text-muted-foreground"> (you)</span>}
        </span>
        <span className="block truncate text-[13px] text-muted-foreground">{person.email}</span>
        <span className="block text-[13px] text-muted-foreground">{signIn(person)}</span>
      </span>
      {!person.is_you && (
        <Button
          variant="ghost"
          size="icon"
          className="tap-area"
          aria-label={`Change ${person.name}`}
          onClick={onChoose}
        >
          <Ellipsis aria-hidden />
        </Button>
      )}
    </li>
  );
}

function ErrorLine({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="text-[13px] text-destructive">
      {errorMessage(error)}
    </p>
  );
}

function usePeopleChanged() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: listPeopleQueryKey() });
}

function AddDialog({
  open,
  onClose,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  onAdded: (link: Link) => void;
}) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const changed = usePeopleChanged();
  const add = useMutation({ ...addPersonMutation(), onSuccess: changed });
  const close = () => {
    add.reset();
    onClose();
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate(
      { body: { name, email } },
      {
        onSuccess: (link) => {
          onAdded({ ...link, name: name.trim() });
          setName('');
          setEmail('');
        },
      },
    );
  };
  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Add somebody</DialogTitle>
            <DialogDescription>
              They get an empty hub of their own. You get a link to send them.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="person-name">Name</Label>
            <Input
              id="person-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={100}
              autoComplete="off"
              required
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="person-email">Email</Label>
            <Input
              id="person-email"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              maxLength={320}
              autoComplete="off"
              required
            />
          </div>
          <ErrorLine error={add.error} />
          <DialogFooter>
            <Button type="submit" disabled={add.isPending}>
              Add and make link
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** What the administrator can do for one person: a new link, a lost device, removing them. */
function PersonDialog({
  person,
  onClose,
  onLink,
}: {
  person: PersonOut | null;
  onClose: () => void;
  onLink: (link: Link) => void;
}) {
  const [removing, setRemoving] = useState(false);
  const changed = usePeopleChanged();
  const makeLink = useMutation({ ...makePersonLinkMutation(), onSuccess: changed });
  const remove = useMutation({ ...removePersonMutation(), onSuccess: changed });
  if (!person) return null;
  const path = { user_id: person.id };
  const send = (reset: boolean) =>
    makeLink.mutate(
      { path, body: { reset } },
      { onSuccess: (link) => onLink({ ...link, name: person.name }) },
    );
  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{removing ? `Remove ${person.name}?` : person.name}</DialogTitle>
          <DialogDescription>
            {removing
              ? 'This deletes their accounts, transactions, budgets and health data for good, and signs them out. Accounts they share stay with the other owner. Backups keep a copy until they expire.'
              : 'Whoever opens a link gets into their hub, so send it only to them.'}
          </DialogDescription>
        </DialogHeader>
        <ErrorLine error={makeLink.error ?? remove.error} />
        {removing ? (
          <DialogFooter>
            <Button variant="secondary" onClick={() => setRemoving(false)}>
              Keep
            </Button>
            <Button
              variant="destructive"
              onClick={() => remove.mutate({ path }, { onSuccess: onClose })}
              disabled={remove.isPending}
            >
              Remove and delete their data
            </Button>
          </DialogFooter>
        ) : (
          <div className="grid gap-2">
            <Button variant="secondary" onClick={() => send(false)} disabled={makeLink.isPending}>
              New link
            </Button>
            {person.last_sign_in && (
              <Button variant="secondary" onClick={() => send(true)} disabled={makeLink.isPending}>
                Lost a device: sign out everywhere, new link
              </Button>
            )}
            <Button variant="destructive" onClick={() => setRemoving(true)}>
              Remove
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** The link, shown this once: the hub keeps only a hash of it. */
function LinkDialog({ link, onClose }: { link: Link | null; onClose: () => void }) {
  const [copied, setCopied] = useState<string>();
  if (!link) return null;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link.url);
      setCopied(link.url);
    } catch {
      // Not allowed here: the field below can still be copied by hand.
    }
  };
  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>A link for {link.name}</DialogTitle>
          <DialogDescription>
            It works once, until {until(link.expires_at)}, and isn’t shown again. On an iPhone, they
            open it in Safari.
          </DialogDescription>
        </DialogHeader>
        <Input
          readOnly
          aria-label="Link"
          value={link.url}
          onFocus={(event) => event.target.select()}
        />
        <DialogFooter>
          <Button onClick={() => void copy()}>
            {copied === link.url ? 'Copied' : 'Copy link'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
