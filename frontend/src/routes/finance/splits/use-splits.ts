import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import {
  addSettlementMutation,
  addSplitPersonMutation,
  deleteSettlementMutation,
  deleteSplitMutation,
  deleteSplitPersonMutation,
  dismissSettlementMutation,
  getSplitsOptions,
  refundSplitMutation,
  settleWithTransactionMutation,
  splitTransactionMutation,
  updateSplitPersonMutation,
} from '@/api/@tanstack/react-query.gen';
import { errorMessage } from '@/lib/errors';
import { invalidateUserLayer } from '../use-transaction-edits';

export const useSplits = () => useQuery(getSplitsOptions());

/** Every change to splits: each moves balances, and most move what the user spent. */
export function useSplitEdits() {
  const queryClient = useQueryClient();
  const changed = {
    onSuccess: () => invalidateUserLayer(queryClient),
    onError: (error: unknown) => {
      toast.error(errorMessage(error));
    },
  };
  return {
    addPerson: useMutation({ ...addSplitPersonMutation(), ...changed }),
    updatePerson: useMutation({ ...updateSplitPersonMutation(), ...changed }),
    deletePerson: useMutation({ ...deleteSplitPersonMutation(), ...changed }),
    split: useMutation({ ...splitTransactionMutation(), ...changed }),
    unsplit: useMutation({ ...deleteSplitMutation(), ...changed }),
    settle: useMutation({ ...addSettlementMutation(), ...changed }),
    settleWith: useMutation({ ...settleWithTransactionMutation(), ...changed }),
    refund: useMutation({ ...refundSplitMutation(), ...changed }),
    dismiss: useMutation({ ...dismissSettlementMutation(), ...changed }),
    undoSettlement: useMutation({ ...deleteSettlementMutation(), ...changed }),
  };
}
