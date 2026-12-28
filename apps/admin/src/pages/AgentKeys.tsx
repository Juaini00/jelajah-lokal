import { useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Ban, Copy, KeyRound, Plus } from 'lucide-react'
import { api, describeError } from '../lib/api'
import { formatDate, timeAgo } from '../lib/format'
import { keys, useAgentKeys } from '../lib/queries'
import type { AgentKey, CreatedAgentKey } from '../lib/types'
import { SLUG_PATTERN, fieldId, focusField } from '../lib/validation'
import { EmptyState, ErrorBanner, Field, PageHeader, Skeleton, Spinner } from '../ui/controls'
import { confirm, Dialog, toast } from '../ui/feedback'

const statusOf = (key: AgentKey) => (key.revokedAt ? { label: 'Dicabut', tone: 'neutral' } : new Date(key.expiresAt) <= new Date() ? { label: 'Kedaluwarsa', tone: 'warning' } : { label: 'Aktif', tone: 'success' })

export function AgentKeys() {
  const client = useQueryClient()
  const list = useAgentKeys()
  const [creating, setCreating] = useState(false)
  const refresh = () => client.invalidateQueries({ queryKey: keys.agentKeys })

  async function revoke(key: AgentKey) {
    if (!await confirm({ title: `Cabut kunci …${key.hint} milik ${key.name}?`, message: 'Agen yang memakai kunci ini langsung ditolak. Kunci yang dicabut tidak bisa diaktifkan lagi.', confirmLabel: 'Cabut kunci', tone: 'danger' })) return
    try {
      await api.post(`/mcp-keys/${key.id}/revoke`)
      toast.success('Kunci dicabut')
    } catch (error) { toast.error('Kunci belum dicabut', describeError(error).title) } finally { void refresh() }
  }

  const add = <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}><Plus size={16} />Buat kunci</button>
  return <div className="page">
    <PageHeader title="Kunci agen" description="Satu kunci untuk satu agen MCP, supaya perubahannya bisa dikenali dan aksesnya bisa dicabut." actions={add} />
    <ErrorBanner error={list.error} onRetry={() => void list.refetch()} />
    {list.isPending ? <Skeleton rows={4} /> : !list.data?.length ? (!list.error && <EmptyState icon={<KeyRound size={28} />} title="Belum ada kunci agen" action={add}>Agen dengan kunci bisa membaca draft dan menerapkan metadata. Agen tidak bisa menerbitkan atau menghapus.</EmptyState>)
      : <div className="table-card">
        <table className="data-table">
          <thead><tr><th>Agen</th><th>Status</th><th>Berlaku sampai</th><th>Terakhir dipakai</th><th className="hide-sm">Dibuat</th><th className="actions-col"><span className="sr-only">Aksi</span></th></tr></thead>
          <tbody>
            {list.data.map(key => {
              const status = statusOf(key)
              return <tr key={key.id}>
                <td className="cell-title"><strong>{key.name}</strong><small>…{key.hint}</small></td>
                <td><span className={`badge badge-${status.tone}`}>{status.label}</span></td>
                <td>{formatDate(key.expiresAt)}</td>
                <td>{key.lastUsedAt ? timeAgo(key.lastUsedAt) : <span className="muted">Belum pernah</span>}</td>
                <td className="hide-sm">{formatDate(key.createdAt)} · {key.createdBy}</td>
                <td className="actions-col">{!key.revokedAt && <button type="button" className="icon-button danger" aria-label={`Cabut kunci …${key.hint} milik ${key.name}`} title="Cabut kunci" onClick={() => void revoke(key)}><Ban size={16} /></button>}</td>
              </tr>
            })}
          </tbody>
        </table>
      </div>}
    {creating && <CreateKey onClose={() => setCreating(false)} onCreated={() => void refresh()} />}
  </div>
}

function CreateKey({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState('')
  const [days, setDays] = useState('90')
  const [attempted, setAttempted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [created, setCreated] = useState<CreatedAgentKey | null>(null)
  const nameIssue = name.length >= 2 && name.length <= 40 && SLUG_PATTERN.test(name) ? '' : 'Pakai 2–40 huruf kecil, angka, atau tanda hubung.'

  async function submit(event: FormEvent) {
    event.preventDefault()
    setAttempted(true)
    if (nameIssue) { focusField('agentName'); return }
    setBusy(true); setError(null)
    try {
      const { data } = await api.post<{ data: CreatedAgentKey }>('/mcp-keys', { name, expiresInDays: Number(days) })
      setCreated(data)
      onCreated()
    } catch (failure) { setError(failure) } finally { setBusy(false) }
  }
  async function copy() {
    try { await navigator.clipboard.writeText(created!.secret); toast.success('Kunci disalin') } catch { toast.error('Tidak dapat menyalin', 'Pilih teksnya lalu salin sendiri.') }
  }

  if (created) return <Dialog open onClose={onClose} dismissible={false} title={`Kunci untuk ${created.key.name}`} description="Simpan sekarang. Kunci ini tidak bisa ditampilkan lagi."
    footer={<button type="button" className="btn btn-primary" onClick={onClose}>Sudah saya simpan</button>}>
    <div className="input-group">
      <input readOnly value={created.secret} aria-label="Kunci agen" onFocus={event => event.target.select()} />
      <button type="button" className="btn btn-sm btn-soft" onClick={() => void copy()}><Copy size={14} />Salin</button>
    </div>
    <p className="field-hint">Kirim di header <code>X-MCP-API-Key</code>. Berlaku sampai {formatDate(created.key.expiresAt)}.</p>
  </Dialog>
  return <Dialog open onClose={onClose} busy={busy} title="Buat kunci agen" footer={<>
    <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>Batal</button>
    <button type="submit" form="agent-key-form" className="btn btn-primary" disabled={busy}>{busy ? <Spinner /> : <KeyRound size={16} />}Buat kunci</button>
  </>}>
    <form id="agent-key-form" className="stack" onSubmit={event => void submit(event)} noValidate>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <Field path="agentName" label="Nama agen" error={attempted ? nameIssue : ''} hint="Tampil di riwayat, misalnya claude-riset. Nama yang sama berarti agen yang sama.">
        <input id={fieldId('agentName')} value={name} autoFocus onChange={event => setName(event.target.value.toLowerCase().replace(/\s+/g, '-'))} aria-invalid={attempted && !!nameIssue} />
      </Field>
      <Field path="expiresInDays" label="Berlaku selama">
        <select id={fieldId('expiresInDays')} value={days} onChange={event => setDays(event.target.value)}>
          <option value="30">30 hari</option><option value="90">90 hari</option><option value="180">180 hari</option><option value="365">1 tahun</option>
        </select>
      </Field>
    </form>
  </Dialog>
}
