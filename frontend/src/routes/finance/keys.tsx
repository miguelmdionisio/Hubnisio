import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound } from 'lucide-react';
import { useId, useState } from 'react';
import {
  getBankAppOptions,
  getBankAppQueryKey,
  linkTrading212Mutation,
  listConnectionsQueryKey,
  saveBankAppMutation,
} from '@/api/@tanstack/react-query.gen';
import { KeyDialog, KeyField } from '@/components/key-dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatRelative } from '@/lib/format';

export function useBankApp() {
  return useQuery(getBankAppOptions());
}

/** The person's own Enable Banking key: whether there is one, and a way to change it. */
export function BankKeyRow({ onChange }: { onChange: () => void }) {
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
      <Button variant="ghost" onClick={onChange}>
        {appId ? 'Replace' : 'Add'}
      </Button>
    </div>
  );
}

export function BankKeyDialog({
  open,
  onClose,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const fileId = useId();
  const queryClient = useQueryClient();
  const app = useBankApp();
  const [appId, setAppId] = useState('');
  const [pem, setPem] = useState('');
  const save = useMutation({
    ...saveBankAppMutation(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: getBankAppQueryKey() });
      void queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() });
    },
  });
  const close = () => {
    // The key doesn't outlive the form.
    setPem('');
    setAppId('');
    save.reset();
    onClose();
  };
  const choose = async (file: File | undefined) => {
    if (!file) return;
    setPem(await file.text());
    // Enable Banking names the file after the application.
    setAppId(file.name.replace(/\.pem$/i, '').replace(/ ?\(\d+\)$/, ''));
  };
  const other = app.data?.app_id && appId.trim() && app.data.app_id !== appId.trim();
  return (
    <KeyDialog
      open={open}
      onClose={close}
      title="Enable Banking key"
      description={
        <>
          The .pem file from your application at Enable Banking. The application must allow this
          redirect address: <span className="break-all select-all">{app.data?.redirect_url}</span>
        </>
      }
      error={save.error}
      pending={save.isPending}
      onSave={() =>
        save.mutate(
          { body: { app_id: appId, private_key: pem } },
          {
            onSuccess: () => {
              close();
              onSaved();
            },
          },
        )
      }
    >
      <div className="grid gap-1.5">
        <Label htmlFor={fileId}>Key file</Label>
        {/* No `accept`: iPhones grey out .pem files when it's set. */}
        <Input
          id={fileId}
          type="file"
          onChange={(event) => void choose(event.target.files?.[0])}
          required
        />
      </div>
      <KeyField label="Application ID" type="text" value={appId} onChange={setAppId} />
      {other && (
        <p className="text-[13px] text-muted-foreground">
          This is another application, so you’ll need to link your banks again.
        </p>
      )}
    </KeyDialog>
  );
}

export function BrokerKeyDialog({
  open,
  onClose,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const queryClient = useQueryClient();
  const [key, setKey] = useState('');
  const [secret, setSecret] = useState('');
  const save = useMutation({
    ...linkTrading212Mutation(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() }),
  });
  const close = () => {
    setKey('');
    setSecret('');
    save.reset();
    onClose();
  };
  return (
    <KeyDialog
      open={open}
      onClose={close}
      title="Trading 212 key"
      description="In Trading 212: Settings, API. Tick only Account data, History, Portfolio and Metadata, so the key can read but never trade."
      error={save.error}
      pending={save.isPending}
      onSave={() =>
        save.mutate(
          { body: { key, secret } },
          {
            onSuccess: () => {
              close();
              onSaved();
            },
          },
        )
      }
    >
      <KeyField label="API key" value={key} onChange={setKey} />
      <KeyField label="API secret" value={secret} onChange={setSecret} />
    </KeyDialog>
  );
}
