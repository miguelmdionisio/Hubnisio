import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { KeyRound, MonitorSmartphone } from 'lucide-react';
import { type ReactNode, useState } from 'react';
import {
  getMeOptions,
  listDevicesOptions,
  listDevicesQueryKey,
  listPasskeysOptions,
  listPasskeysQueryKey,
  removeDeviceMutation,
  removePasskeyMutation,
} from '@/api/@tanstack/react-query.gen';
import { addPasskey, getPasskeyOptions, logout } from '@/api/sdk.gen';
import type { DeviceOut, PasskeyOut } from '@/api/types.gen';
import { PageHeader } from '@/components/app-shell';
import { Button } from '@/components/ui/button';
import { errorMessage } from '@/lib/errors';
import { formatRelative } from '@/lib/format';
import { createPasskey, passkeyError } from '@/lib/passkeys';
import { QueryView } from '../overview/panel';

/** The member's passkeys and signed-in devices. Changing them asks for the passkey again. */
export function SecurityPage() {
  const passkeys = useQuery(listPasskeysOptions());
  const devices = useQuery(listDevicesOptions());
  return (
    <>
      <PageHeader title="Security" />
      <div className="max-w-xl">
        <Heading id="passkeys">Passkeys</Heading>
        <QueryView query={passkeys} skeleton="h-24 rounded-[18px]">
          {(data) => <Passkeys passkeys={data} />}
        </QueryView>
        <Heading id="devices">Signed-in devices</Heading>
        <QueryView query={devices} skeleton="h-24 rounded-[18px]">
          {(data) => <Devices devices={data} />}
        </QueryView>
        <SignOut />
      </div>
    </>
  );
}

function Heading({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h2 id={id} className="mt-4 mb-1 px-1 text-[13px] font-semibold text-faint first:mt-0">
      {children}
    </h2>
  );
}

function Row({
  icon,
  name,
  note,
  action,
}: {
  icon: ReactNode;
  name: string;
  note: string;
  action: ReactNode;
}) {
  return (
    <li className="flex min-h-11 items-center gap-3 px-3 py-2.5">
      <span
        className="grid size-[34px] shrink-0 place-items-center rounded-full bg-surface-2"
        aria-hidden
      >
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium">{name}</span>
        <span className="block text-[13px] text-muted-foreground">{note}</span>
      </span>
      {action}
    </li>
  );
}

function ErrorLine({ error }: { error: string | undefined }) {
  if (!error) return null;
  return (
    <p role="alert" className="mt-2 px-1 text-[13px] text-destructive">
      {error}
    </p>
  );
}

function Passkeys({ passkeys }: { passkeys: PasskeyOut[] }) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: listPasskeysQueryKey() });
    void queryClient.invalidateQueries({ queryKey: listDevicesQueryKey() });
  };
  const remove = useMutation({ ...removePasskeyMutation(), onSuccess: refresh });
  const add = useMutation({
    mutationFn: async () => {
      const { data } = await getPasskeyOptions({ throwOnError: true });
      const credential = await createPasskey(data.options);
      await addPasskey({
        body: { challenge_id: data.challenge_id, credential },
        throwOnError: true,
      });
    },
    onSuccess: refresh,
  });
  return (
    <>
      <ul aria-labelledby="passkeys" className="rounded-[18px] bg-surface p-1.5">
        {passkeys.map((passkey) => (
          <Row
            key={passkey.id}
            icon={<KeyRound className="size-4" />}
            name={passkey.name}
            note={
              passkey.last_used_at
                ? `Used ${formatRelative(passkey.last_used_at)}`
                : `Added ${formatRelative(passkey.created_at)}`
            }
            action={
              passkeys.length > 1 && (
                <Button
                  variant="ghost"
                  onClick={() => remove.mutate({ path: { passkey_id: passkey.id } })}
                  disabled={remove.isPending}
                >
                  Remove
                </Button>
              )
            }
          />
        ))}
      </ul>
      <Button
        className="mt-2"
        variant="secondary"
        onClick={() => add.mutate()}
        disabled={add.isPending}
      >
        Add a passkey
      </Button>
      <ErrorLine
        error={
          add.error
            ? passkeyError(add.error, errorMessage)
            : remove.error
              ? errorMessage(remove.error)
              : undefined
        }
      />
    </>
  );
}

function Devices({ devices }: { devices: DeviceOut[] }) {
  const queryClient = useQueryClient();
  const remove = useMutation({
    ...removeDeviceMutation(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: listDevicesQueryKey() }),
  });
  if (devices.length === 0) {
    return <p className="px-1 text-[13px] text-muted-foreground">No device is signed in.</p>;
  }
  return (
    <>
      <ul aria-labelledby="devices" className="rounded-[18px] bg-surface p-1.5">
        {devices.map((device) => (
          <Row
            key={device.id}
            icon={<MonitorSmartphone className="size-4" />}
            name={device.device}
            note={device.current ? 'This device' : `Seen ${formatRelative(device.last_seen_at)}`}
            action={
              !device.current && (
                <Button
                  variant="ghost"
                  onClick={() => remove.mutate({ path: { session_id: device.id } })}
                  disabled={remove.isPending}
                >
                  Sign out
                </Button>
              )
            }
          />
        ))}
      </ul>
      <ErrorLine error={remove.error ? errorMessage(remove.error) : undefined} />
    </>
  );
}

/** Sign this device out. The development user has no session to end. */
function SignOut() {
  const me = useQuery(getMeOptions());
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string>();
  if (!me.data?.signed_in) return null;
  const signOut = async () => {
    try {
      await logout({ throwOnError: true });
      queryClient.clear();
      await navigate({ to: '/login', replace: true });
    } catch (caught) {
      setError(errorMessage(caught));
    }
  };
  return (
    <>
      <Button className="mt-4" variant="secondary" onClick={() => void signOut()}>
        Sign out
      </Button>
      <ErrorLine error={error} />
    </>
  );
}
