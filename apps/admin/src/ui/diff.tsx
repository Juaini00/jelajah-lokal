import { useMemo } from 'react'
import { diffWords } from '../lib/diff'

/** Removed and added words, also told apart without colour and by screen readers. */
export function WordDiff({ before, after }: { before: string; after: string }) {
  const changes = useMemo(() => diffWords(before, after), [before, after])
  return <div className="word-diff">
    {changes.map((change, i) => change.kind === 'same' ? <span key={i}>{change.text}</span>
      : change.kind === 'removed' ? <del key={i}><span className="sr-only">[dihapus: </span>{change.text}<span className="sr-only">]</span></del>
        : <ins key={i}><span className="sr-only">[ditambah: </span>{change.text}<span className="sr-only">]</span></ins>)}
  </div>
}
