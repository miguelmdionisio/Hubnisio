import { useQuery } from '@tanstack/react-query';
import { Landmark } from 'lucide-react';
import { useState } from 'react';
import { listBankCountriesOptions, listBanksOptions } from '@/api/@tanstack/react-query.gen';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { errorMessage } from '@/lib/errors';
import { useConnections, useStartConnection } from './use-connections';

const HOUR = 60 * 60_000;
const regions = new Intl.DisplayNames('en-GB', { type: 'region' });

/** The device's country, such as PT from "pt-PT". */
function deviceCountry(): string | undefined {
  return new Intl.Locale(navigator.language || 'en-GB').region;
}

/** Every bank the person's application covers, by country. Choosing one leaves for the bank. */
export function BankPicker() {
  const [chosen, setChosen] = useState<string>();
  const [filter, setFilter] = useState('');
  const connections = useConnections();
  const countries = useQuery({ ...listBankCountriesOptions(), staleTime: HOUR });
  const known = countries.data ?? [];
  // Another bank is likely where the last one was.
  const likely = [
    ...(connections.data?.map((one) => one.institution_country) ?? []),
    deviceCountry(),
  ].find((code) => code && known.includes(code));
  const country = chosen ?? likely ?? known[0];
  const banks = useQuery({
    ...listBanksOptions({ query: { country: country ?? '' } }),
    enabled: Boolean(country) && !connections.isPending,
    staleTime: HOUR,
  });
  const start = useStartConnection();
  const needle = filter.trim().toLowerCase();
  const shown = banks.data?.filter((bank) => bank.name.toLowerCase().includes(needle));
  const failed = countries.error ?? banks.error;
  if (failed) return <p className="text-sm text-destructive">{errorMessage(failed)}</p>;
  if (!country) return <Skeleton className="h-24 w-full" />;

  const options = known
    .map((code) => ({ code, name: regions.of(code) ?? code }))
    .sort((a, b) => a.name.localeCompare(b.name));
  return (
    <div className="grid gap-3">
      <div className="flex gap-2">
        <Select value={country} onValueChange={setChosen}>
          <SelectTrigger className="w-36 shrink-0" aria-label="Country">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {options.map((option) => (
              <SelectItem key={option.code} value={option.code}>
                {option.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Input
          placeholder="Search banks"
          aria-label="Search banks"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      <div className="max-h-80 space-y-1 overflow-y-auto">
        {banks.isPending && <Skeleton className="h-24 w-full" />}
        {shown?.length === 0 && (
          <p className="text-sm text-muted-foreground">
            {needle ? `No bank matches “${filter}”.` : 'No banks here.'}
          </p>
        )}
        {shown?.map((bank) => (
          <button
            key={bank.name}
            type="button"
            disabled={start.isPending}
            onClick={() => start.mutate({ body: { institution_name: bank.name, country } })}
            className="flex min-h-11 w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm hover:bg-muted disabled:opacity-50"
          >
            {bank.logo ? (
              <img src={bank.logo} alt="" className="size-6 rounded object-contain" />
            ) : (
              <Landmark className="size-6 text-muted-foreground" aria-hidden />
            )}
            <span className="flex-1">{bank.name}</span>
            {bank.beta && <Badge variant="outline">Beta</Badge>}
          </button>
        ))}
      </div>
      {start.isPending && (
        <p className="text-sm text-muted-foreground">Opening your bank's authorization page…</p>
      )}
      {start.isError && <p className="text-sm text-destructive">{errorMessage(start.error)}</p>}
    </div>
  );
}
