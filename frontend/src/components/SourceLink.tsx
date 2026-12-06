import { FileLink } from './FilePreview';
import { sourceUrl } from '../api/client';
import type { SourceRef } from '../api/types';
import { IconLink } from './Icons';

/**
 * Ссылка на исходный файл запуска. Локатор (например, A02 / RQ-25)
 * показывается отдельно от ссылки — это адрес внутри документа.
 */
export function SourceLink({ runId, source }: { runId: string; source: SourceRef }) {
  return (
    <FileLink
      className="source-link"
      href={sourceUrl(runId, source.file_id)}
      title={`Открыть ${source.file_id} · ${source.locator}`}
    >
      <IconLink size={11} />
      {source.file_id}
      <span className="muted">·</span>
      {source.locator}
    </FileLink>
  );
}

export function SourceList({ runId, sources }: { runId: string; sources: SourceRef[] }) {
  if (!sources.length) return <span className="muted">—</span>;
  return (
    <span className="chips">
      {sources.map((source, index) => (
        <SourceLink key={`${source.file_id}:${source.locator}:${index}`} runId={runId} source={source} />
      ))}
    </span>
  );
}
