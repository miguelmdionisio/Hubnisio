import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import {
  getBankAppQueryKey,
  listBankCountriesQueryKey,
  listConnectionsQueryKey,
  saveBankAppMutation,
} from '@/api/@tanstack/react-query.gen';
import { CopyButton } from '@/components/copy-button';
import { KeyField, KeyForm } from '@/components/key-form';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatRelative } from '@/lib/format';
import { BankPicker } from '@/routes/finance/bank-picker';
import { useBankApp } from '@/routes/finance/keys';
import { Done, External, Fields, Guide, Step } from './guide';

/**
 * Linking banks through the person's own Enable Banking application. The names in quotes and
 * the order follow its public guides (enablebanking.com/docs/api: control-panel and
 * linked-accounts), read in December 2026.
 */
export function BanksGuide() {
  const app = useBankApp();
  const saved = Boolean(app.data?.app_id);
  const redirect = app.data?.redirect_url ?? '';
  return (
    <Guide title="Link your banks">
      <Step number={1} title="Sign in at Enable Banking">
        <p>
          The hub reads your banks through this service.{' '}
          <External href="https://enablebanking.com/sign-in/">Open it</External> and enter your
          email: it sends you a link, with no password.
        </p>
      </Step>
      <Step number={2} title="Register an application">
        <p>
          Under{' '}
          <External href="https://enablebanking.com/cp/applications">API applications</External>,
          fill in the form and choose Register.
        </p>
        <Fields
          items={[
            ['Environment', 'Production'],
            ['Key', 'Generated in the browser'],
            ['Name and description', 'Anything, such as “My hub”'],
            [
              'Redirect URL',
              <span key="url" className="mt-1 flex items-center gap-2">
                <Input
                  readOnly
                  aria-label="Redirect URL"
                  value={redirect}
                  onFocus={(event) => event.target.select()}
                />
                <CopyButton text={redirect} />
              </span>,
            ],
            ['Data protection email', 'Yours'],
            ['Privacy policy and terms', 'Any web address of yours; only you see it'],
          ]}
        />
        <p>Your browser saves a key file ending in .pem. You need it in step 4.</p>
      </Step>
      <Step number={3} title="Add your accounts there">
        <p>
          On the application, choose “Activate by linking accounts” and link each bank account you
          want in the hub. An account you leave out never reaches it.
        </p>
      </Step>
      <Step number={4} title="Give the hub your key">
        {app.data && <BankKey appId={app.data.app_id} savedAt={app.data.saved_at} />}
      </Step>
      <Step number={5} title="Choose your bank">
        {saved ? (
          <>
            <p>You’ll approve it in your bank’s app, then come back here.</p>
            <BankPicker />
          </>
        ) : (
          <p className="text-muted-foreground">Once your key is saved.</p>
        )}
      </Step>
    </Guide>
  );
}

function BankKey({ appId, savedAt }: { appId: string | null; savedAt: string | null }) {
  const [replacing, setReplacing] = useState(false);
  if (appId && !replacing) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Done>Saved{savedAt && ` ${formatRelative(savedAt)}`}</Done>
        <Button variant="ghost" onClick={() => setReplacing(true)}>
          Replace
        </Button>
      </div>
    );
  }
  return <BankKeyForm current={appId} onSaved={() => setReplacing(false)} />;
}

function BankKeyForm({ current, onSaved }: { current: string | null; onSaved: () => void }) {
  const fileId = useId();
  const queryClient = useQueryClient();
  const [appId, setAppId] = useState('');
  const [pem, setPem] = useState('');
  const save = useMutation({
    ...saveBankAppMutation(),
    onSuccess: async () => {
      void queryClient.invalidateQueries({ queryKey: listConnectionsQueryKey() });
      void queryClient.invalidateQueries({ queryKey: listBankCountriesQueryKey() });
      await queryClient.invalidateQueries({ queryKey: getBankAppQueryKey() });
      onSaved();
    },
  });
  const choose = async (file: File | undefined) => {
    if (!file) return;
    setPem(await file.text());
    // Enable Banking names the file after the application.
    setAppId(file.name.replace(/\.pem$/i, '').replace(/ ?\(\d+\)$/, ''));
  };
  return (
    <KeyForm
      label="Enable Banking key"
      error={save.error}
      pending={save.isPending}
      onSave={() => save.mutate({ body: { app_id: appId, private_key: pem } })}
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
      {current && appId.trim() && appId.trim() !== current && (
        <p className="text-[13px] text-muted-foreground">
          This is another application, so you’ll need to link your banks again.
        </p>
      )}
    </KeyForm>
  );
}
