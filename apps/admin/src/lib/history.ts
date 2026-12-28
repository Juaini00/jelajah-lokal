import type { DraftEvent } from './types'
import { labelFor } from './validation'

const verbs: Record<DraftEvent['action'], string> = {
  baseline: 'Isi sebelum riwayat dicatat', created: 'Draft dibuat', saved: 'Disimpan', metadata_applied: 'Usulan AI diterapkan',
  restored: 'Versi lama dipulihkan', published: 'Diterbitkan', unpublished: 'Ditarik dari publik', deleted: 'Draft dihapus',
}
export const actionLabel = (event: DraftEvent) =>
  event.action === 'saved' && event.autosave ? 'Disimpan otomatis' : event.action === 'restored' ? `Dipulihkan dari r${event.restoredFrom}` : verbs[event.action]
export const actorLabel = (event: DraftEvent) => (!event.actor ? 'Tidak tercatat' : event.actor.kind === 'agent' ? `Agen ${event.actor.name}` : event.actor.name)
export const fieldList = (event: DraftEvent) => event.fields.map(labelFor).join(', ')
