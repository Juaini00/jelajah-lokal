import { History } from 'lucide-react'
import { formatDate, timeAgo } from '../lib/format'
import { actionLabel, actorLabel, fieldList } from '../lib/history'
import { useActivity } from '../lib/queries'
import { Link } from '../lib/router'
import { EmptyState, ErrorBanner, PageHeader, Skeleton } from '../ui/controls'

export function Activity() {
  const activity = useActivity()
  return <div className="page">
    <PageHeader title="Aktivitas" description="200 perubahan terakhir pada semua artikel, oleh orang dan agen." />
    <ErrorBanner error={activity.error} onRetry={() => void activity.refetch()} />
    {activity.isPending ? <Skeleton rows={6} /> : !activity.data?.length ? (!activity.error && <EmptyState icon={<History size={28} />} title="Belum ada aktivitas">Setiap simpan, usulan AI yang diterapkan, dan terbit akan muncul di sini.</EmptyState>)
      : <div className="table-card">
        <table className="data-table">
          <thead><tr><th>Artikel</th><th>Perubahan</th><th>Oleh</th><th>Waktu</th></tr></thead>
          <tbody>
            {activity.data.map(event => <tr key={event.id}>
              <td className="cell-title">{event.articleDocumentId ? <Link to={`/articles/${event.articleDocumentId}/history`} className="row-link">{event.articleTitle || <em>Draft tanpa judul</em>}</Link> : <span>{event.articleTitle || <em>Draft tanpa judul</em>} <span className="muted">(sudah dihapus)</span></span>}<small>r{event.revision}</small></td>
              <td>{actionLabel(event)}{event.fields.length > 0 && <small className="muted"> · {fieldList(event)}</small>}</td>
              <td>{actorLabel(event)}</td>
              <td title={formatDate(event.createdAt)}>{timeAgo(event.createdAt)}</td>
            </tr>)}
          </tbody>
        </table>
      </div>}
  </div>
}
