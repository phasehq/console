import {
  ApiEnvironmentSyncEventStatusChoices,
  ApiEnvironmentSyncStatusChoices,
} from '@/apollo/graphql'
import {
  FaCheckCircle,
  FaClock,
  FaHourglassEnd,
  FaMinusCircle,
  FaTimesCircle,
} from 'react-icons/fa'
import Spinner from '../common/Spinner'

export const SyncStatusIndicator = (props: {
  status: ApiEnvironmentSyncStatusChoices | ApiEnvironmentSyncEventStatusChoices
  showLabel?: boolean
}) => {
  const { status, showLabel } = props

  if (status === ApiEnvironmentSyncStatusChoices.Completed) {
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <FaCheckCircle className="text-emerald-500 shrink-0" />
        {showLabel && <span>Synced</span>}
      </div>
    )
  } else if (status === ApiEnvironmentSyncStatusChoices.Failed) {
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <FaTimesCircle className="text-red-500 shrink-0" />
        {showLabel && <span>Failed</span>}
      </div>
    )
  } else if (status === ApiEnvironmentSyncStatusChoices.TimedOut) {
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <FaHourglassEnd className="text-amber-500 shrink-0" />
        {showLabel && <span>Timed out</span>}
      </div>
    )
  } else if (status === ApiEnvironmentSyncStatusChoices.Cancelled) {
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <FaMinusCircle className="text-neutral-500 shrink-0" />
        {showLabel && <span>Skipped</span>}
      </div>
    )
  } else if (status === ApiEnvironmentSyncStatusChoices.Queued) {
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <FaClock className="text-neutral-500 shrink-0" />
        {showLabel && <span>Queued</span>}
      </div>
    )
  } else
    return (
      <div className="flex items-center gap-1.5 text-xs">
        <Spinner size="xs" color="amber" />
        {showLabel && <span>Syncing</span>}
      </div>
    )
}
