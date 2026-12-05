import { documentsArchiveUrl } from '../../api/client';
import { IconDownload } from '../../components/Icons';

export function DownloadAll({ runId }: { runId: string }) {
  return (
    <a className="btn btn--secondary" href={documentsArchiveUrl(runId)} download
       title="Скачать все выходные документы этого расчёта одним ZIP">
      <IconDownload size={17} /> Скачать всё <small>ZIP</small>
    </a>
  );
}
