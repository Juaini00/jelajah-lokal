import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, History as HistoryIcon, RotateCcw } from 'lucide-react'
import { api, describeError, isApiError } from '../lib/api'
import { fieldAsText } from '../lib/diff'
import { formatDate, timeAgo } from '../lib/format'
import { actionLabel, actorLabel, fieldList } from '../lib/history'
import { keys, storeArticle, useArticle, useAuthors, useCategories, useHistory, useMedia, useVersion } from '../lib/queries'
import { Link, navigate } from '../lib/router'
import { pickWriting, writingKeys, type Restored, type Writing } from '../lib/types'
import { fieldLabels, labelFor } from '../lib/validation'
import { EmptyState, ErrorBanner, PageHeader, Skeleton, Spinner } from '../ui/controls'
import { WordDiff } from '../ui/diff'
import { confirm, toast } from '../ui/feedback'

type Base = 'previous' | 'current' | 'none'

export function HistoryPage({ id }: { id: string }) {
  const client = useQueryClient()
  const article = useArticle(id)
  const history = useHistory(id)
  const [picked, setPicked] = useState<string | null>(null)
  const [base, setBase] = useState<Base>('previous')
  const [restoring, setRestoring] = useState(false)

  const versions = useMemo(() => (history.data ?? []).filter(event => event.hasVersion), [history.data])
  const selected = versions.find(event => event.id === picked) ?? versions[0]
  const previous = selected && versions[versions.indexOf(selected) + 1]
  const version = useVersion(id, selected)
  const older = useVersion(id, base === 'previous' ? previous : undefined)
  const current = article.data
  const isCurrent = !!selected && selected.revision === current?.revision

  async function restore() {
    if (!selected || !current) return
    if (!await confirm({
      title: `Pulihkan r${selected.revision} sebagai draft?`,
      message: 'Isi versi ini menjadi draft terbaru. Draft yang sekarang tetap ada di riwayat, dan versi publik tidak berubah.',
      confirmLabel: 'Pulihkan sebagai draft',
    })) return
    setRestoring(true)
    try {
      const { data } = await api.post<{ data: Restored }>(`/articles/${id}/restore`, { revision: current.revision, fromRevision: selected.revision })
      storeArticle(client, data.article)
      toast.success(`Dipulihkan sebagai draft r${data.article.revision}`, data.dropped.length ? `Tidak ikut karena sudah dihapus: ${data.dropped.map(field => (field === 'body' ? 'foto di isi artikel' : labelFor(field).toLowerCase())).join(', ')}.` : 'Belum diterbitkan.')
      void navigate(`/articles/${id}`)
    } catch (error) {
      if (isApiError(error, 'ARTICLE_CHANGED')) { void article.refetch(); void client.invalidateQueries({ queryKey: keys.history(id) }) }
      toast.error('Versi belum dipulihkan', describeError(error).title)
    } finally { setRestoring(false) }
  }

  const back = <Link to={`/articles/${id}`} className="back-link"><ArrowLeft size={16} />Kembali ke artikel</Link>
  return <div className="page">
    {back}
    <PageHeader title="Riwayat draft" description={current ? current.title || 'Draft tanpa judul' : undefined} />
    <ErrorBanner error={history.error ?? article.error} onRetry={() => { void history.refetch(); void article.refetch() }} />
    {history.isPending ? <Skeleton rows={5} /> : !history.data?.length ? (!history.error && <EmptyState icon={<HistoryIcon size={28} />} title="Belum ada riwayat">Riwayat dicatat mulai dari simpan berikutnya, termasuk isi sebelum perubahan itu.</EmptyState>)
      : <div className="split">
        <section className="card list-pane history-list" aria-label="Perubahan">
          <ol className="pick-list">
            {history.data.map(event => {
              const body = <>
                <span>{actionLabel(event)}</span>
                <small>r{event.revision} · {actorLabel(event)} · <time dateTime={event.createdAt} title={formatDate(event.createdAt)}>{timeAgo(event.createdAt)}</time></small>
                {event.fields.length > 0 && <small>{fieldList(event)}</small>}
              </>
              return <li key={event.id}>{event.hasVersion
                ? <button type="button" className={event === selected ? 'selected' : ''} aria-current={event === selected ? 'true' : undefined} onClick={() => setPicked(event.id)}>{body}</button>
                : <div className="history-note">{body}</div>}</li>
            })}
          </ol>
        </section>
        {selected && <section className="card work-pane" aria-labelledby="version-title">
          <header className="card-header">
            <div><h2 id="version-title">Versi r{selected.revision}{isCurrent ? ' · draft sekarang' : ''}</h2><p>{actionLabel(selected)} · {actorLabel(selected)} · {formatDate(selected.createdAt)}</p></div>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => void restore()} disabled={isCurrent || restoring || !version.data || !current}>{restoring ? <Spinner size={14} /> : <RotateCcw size={14} />}Pulihkan</button>
          </header>
          <label className="compare-with">Tampilkan
            <select value={base} onChange={event => setBase(event.target.value as Base)}>
              <option value="previous">perubahan dari versi sebelumnya</option>
              <option value="current">perbedaan dengan draft sekarang</option>
              <option value="none">isi lengkap versi ini</option>
            </select>
          </label>
          <ErrorBanner error={version.error ?? older.error} onRetry={() => { void version.refetch(); void older.refetch() }} />
          {!version.data || (base === 'previous' && previous && !older.data) ? (!version.error && !older.error && <Skeleton rows={3} height={64} />)
            : base === 'none' || (base === 'previous' && !previous) ? <Contents content={version.data.content as Writing} />
              : base === 'previous' ? <Compared before={older.data!.content as Writing} after={version.data.content as Writing} />
                // Read as "what restoring would do": from the current draft to this version.
                : current && <Compared before={pickWriting(current)} after={version.data.content as Writing} />}
        </section>}
      </div>}
  </div>
}

function useNames() {
  const categories = useCategories()
  const authors = useAuthors()
  const media = useMedia()
  return (id: string) => [...(categories.data ?? []), ...(authors.data ?? [])].find(item => item.documentId === id)?.name ?? media.data?.find(item => item.documentId === id)?.publicId.split('/').pop()
}

function Compared({ before, after }: { before: Writing; after: Writing }) {
  const names = useNames()
  const rows = writingKeys.map(key => ({ key, from: fieldAsText(before, key, names), to: fieldAsText(after, key, names) })).filter(row => row.from !== row.to)
  if (!rows.length) return <p className="muted">Tidak ada perbedaan.</p>
  return <dl className="version-fields">{rows.map(row => <div key={row.key}><dt>{fieldLabels[row.key]}</dt><dd><WordDiff before={row.from} after={row.to} /></dd></div>)}</dl>
}

function Contents({ content }: { content: Writing }) {
  const names = useNames()
  const rows = writingKeys.map(key => ({ key, text: fieldAsText(content, key, names) })).filter(row => row.text)
  if (!rows.length) return <p className="muted">Draft ini masih kosong.</p>
  return <dl className="version-fields">{rows.map(row => <div key={row.key}><dt>{fieldLabels[row.key]}</dt><dd className="word-diff">{row.text}</dd></div>)}</dl>
}
