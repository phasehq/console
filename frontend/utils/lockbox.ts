import { Maybe } from '@/apollo/graphql'
import { humanCheckField } from '@/utils/humanCheck'

export class LockboxFetchError extends Error {
  constructor(public status: number) {
    super('Failed to fetch data')
  }
}

// Server-side: fetches non-secret metadata only (no payload, does not consume a view).
// `visitorIp` is the X-Real-IP the request for the page arrived with: passing it on
// lets the backend's per-IP rate limit count visitors rather than this server.
export const getBox = async (boxId: string, visitorIp?: string | null) => {
  const ip = visitorIp?.trim()
  const res = await fetch(`${process.env.BACKEND_API_BASE}/lockbox/${boxId}`, {
    cache: 'no-store',
    headers: ip && /^[0-9a-fA-F:.]{2,45}$/.test(ip) ? { 'X-Real-IP': ip } : undefined,
  })

  if (!res.ok) {
    throw new LockboxFetchError(res.status)
  }

  return res.json()
}

export class RevealError extends Error {
  constructor(
    public status: number,
    public code?: string
  ) {
    super('Failed to reveal box')
  }
}

// Client-side: reveals the secret. This is the only call that returns the payload
// and the only one that consumes a view — fired when the user clicks "View Secret".
// The session cookie goes along only so that a recent human check pass counts.
export const revealBox = async (boxId: string, humanCheckToken?: string) => {
  const res = await fetch(`${process.env.NEXT_PUBLIC_BACKEND_API_BASE}/lockbox/${boxId}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(humanCheckField(humanCheckToken)),
    credentials: 'include',
    cache: 'no-store',
  })

  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new RevealError(res.status, typeof body?.code === 'string' ? body.code : undefined)
  }

  return res.json()
}

export const boxExpiryString = (expiresAt?: number, allowedViews?: Maybe<number>) => {
  if (!expiresAt && !allowedViews) {
    return 'This box will never expire'
  }

  let expiryDescription = 'This box will expire '

  if (expiresAt) {
    const expiryDate = new Date(expiresAt)
    const now = new Date()
    const millisecondsUntilExpiry = expiryDate.getTime() - now.getTime()

    if (millisecondsUntilExpiry <= 0) {
      return 'This box has expired'
    }

    const secondsUntilExpiry = Math.floor(millisecondsUntilExpiry / 1000)
    const minutesUntilExpiry = Math.floor(secondsUntilExpiry / 60)
    const hoursUntilExpiry = Math.floor(minutesUntilExpiry / 60)
    const daysUntilExpiry = Math.floor(hoursUntilExpiry / 24)

    if (daysUntilExpiry > 0) {
      expiryDescription += `in ${daysUntilExpiry} day${daysUntilExpiry > 1 ? 's' : ''}`
    } else if (hoursUntilExpiry > 0) {
      expiryDescription += `in ${hoursUntilExpiry} hour${hoursUntilExpiry > 1 ? 's' : ''}`
    } else if (minutesUntilExpiry > 0) {
      expiryDescription += `in ${minutesUntilExpiry} minute${minutesUntilExpiry > 1 ? 's' : ''}`
    } else {
      expiryDescription += 'soon'
    }
  }

  if (allowedViews) {
    if (expiresAt) {
      expiryDescription += ' or '
    }
    expiryDescription += `after being viewed ${allowedViews} time${allowedViews > 1 ? 's' : ''}`
  }

  return expiryDescription
}
