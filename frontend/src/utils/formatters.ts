export function formatTimecode(ms: number): string {
  const safeMs = Math.max(0, Math.floor(ms))
  const hours = Math.floor(safeMs / 3600000)
  const mins = Math.floor((safeMs % 3600000) / 60000)
  const secs = Math.floor((safeMs % 60000) / 1000)
  const millis = safeMs % 1000
  return (
    String(hours).padStart(2, '0') +
    ':' +
    String(mins).padStart(2, '0') +
    ':' +
    String(secs).padStart(2, '0') +
    '.' +
    String(millis).padStart(3, '0')
  )
}

export function formatSegmentTime(ms: number): string {
  const safeMs = Math.max(0, Math.floor(ms))
  const hours = Math.floor(safeMs / 3600000)
  const mins = Math.floor((safeMs % 3600000) / 60000)
  const secs = Math.floor((safeMs % 60000) / 1000)
  const tenths = Math.floor((safeMs % 1000) / 100)
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}.${tenths}`
  }
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}.${tenths}`
}

export function formatRulerTickLabel(sec: number, includeHours: boolean): string {
  const totalSec = Math.max(0, Math.floor(sec))
  const h = Math.floor(totalSec / 3600)
  const m = Math.floor((totalSec % 3600) / 60)
  const s = totalSec % 60
  if (includeHours) {
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
  }
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let val = bytes
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx++
  }
  return `${val.toFixed(val >= 100 || idx === 0 ? 0 : 1)} ${units[idx]}`
}

export function shortRuntimeTag(runtimeLabel: string): string {
  if (!runtimeLabel) return 'T4'
  const upper = runtimeLabel.toUpperCase()
  if (upper.includes('CPU')) return 'CPU'
  if (upper.includes('H100')) return 'H100'
  if (upper.includes('G4')) return 'G4'
  if (upper.includes('A100') && upper.includes('80GB')) return 'A100 80GB'
  if (upper.includes('A100')) return 'A100 40GB'
  if (upper.includes('L4')) return 'L4'
  return 'T4'
}
