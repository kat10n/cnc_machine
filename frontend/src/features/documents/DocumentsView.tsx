import { artifactUrl } from '../../api/client';
import type { DocumentRef, Issue } from '../../api/types';
import { documentTitle, DOCUMENT_SHORT, sharedDocument } from '../../lib/documents';
import { IconDownload } from '../../components/Icons';
import { EmptyState } from '../../components/States';
import { DownloadAll } from './DownloadAll';

/**
 * Документы запуска. Ссылки относительные и строятся по run_id + artifact_id,
 * поэтому открываются только в рамках своего расчёта.
 */
export function DocumentsView({
  runId,
  documents,
  sketchIssues,
}: {
  runId: string;
  documents: DocumentRef[];
  sketchIssues?: Issue[];
}) {
  if (!documents.length) {
    return (
      <EmptyState
        title="Комплект не выпущен"
        text="Проверьте статус маршрута и замечания расчёта."
      />
    );
  }

  const shared = documents.filter(sharedDocument);
  const perOperation = documents.filter(doc => !sharedDocument(doc));

  return (
    <div className="stack">
      <div className="card">
        <div className="card__head">
          <h2 className="card__title">Комплект документов</h2>
          <span className="spacer" />
          <DownloadAll runId={runId} />
        </div>
        <div className="card__body">
          {sketchIssues?.map(issue => (
            <p key={issue.code + issue.operation_number} className="small">{issue.message}</p>
          ))}

          {shared.length ? (
            <>
              <div className="eyebrow" style={{ marginBottom: 8 }}>
                На деталь
              </div>
              <div className="doc-list">
                {shared.map((doc) => (
                  <a
                    key={doc.artifact_id}
                    className="doc"
                    href={artifactUrl(runId, doc.artifact_id)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <span className="doc__icon" aria-hidden="true">
                      {DOCUMENT_SHORT[doc.kind] ?? 'ДОК'}
                    </span>
                    <span className="doc__body">
                      <span className="doc__title">{documentTitle(doc.kind, doc.section)}</span>
                      {doc.kind === 'vibration_summary' && (
                        <span className="doc__meta">Напряжение по каналам, пик-фактор и эксцесс · CSV</span>
                      )}
                    </span>
                    <span className="btn btn--quiet">
                      <IconDownload size={14} /> Скачать
                    </span>
                  </a>
                ))}
              </div>
            </>
          ) : null}

          {perOperation.length ? (
            <>
              <div className="eyebrow" style={{ margin: '24px 0 8px' }}>
                По операциям
              </div>
              <div className="doc-list">
                {perOperation.map((doc) => (
                  <a
                    key={doc.artifact_id}
                    className="doc"
                    href={artifactUrl(runId, doc.artifact_id)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <span className="doc__icon" aria-hidden="true">
                      {DOCUMENT_SHORT[doc.kind] ?? 'ДОК'}
                    </span>
                    <span className="doc__body">
                      <span className="doc__title">{documentTitle(doc.kind, doc.section)}</span>
                      <span className="doc__meta">
                        <span>оп. {doc.operation_numbers.join(', ')}</span>
                      </span>
                    </span>
                    <span className="btn btn--quiet">
                      <IconDownload size={14} /> Скачать
                    </span>
                  </a>
                ))}
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
