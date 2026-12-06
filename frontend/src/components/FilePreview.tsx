import { createContext, useContext, useEffect, useState, type ComponentProps, type ReactNode } from 'react';
import { WorkDialog } from './WorkDialog';

const PreviewContext = createContext<(url: string) => void>(() => {});
export function FileLink({ href, children, ...props }: ComponentProps<'a'> & { href: string }) {
  const open = useContext(PreviewContext);
  return <a {...props} href={href} onClick={event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    open(href);
  }}>{children}</a>;
}

export function FilePreviewProvider({ children }: { children: ReactNode }) {
  const [url, open] = useState('');
  return <PreviewContext.Provider value={open}>{children}
    {url && <Preview key={url} url={url} close={() => open('')} />}
  </PreviewContext.Provider>;
}

const documentShell = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; font-src data: blob:"><style>body{margin:0} .docx-wrapper{padding:10px!important}</style>`;
function WordPage({ blob, name }: { blob: Blob; name: string }) {
  const [frame, setFrame] = useState<Document | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!frame) return;
    let active = true;
    const container = frame.createElement('main');
    frame.body.appendChild(container);
    const preventLinks = (event: Event) => event.preventDefault();
    frame.addEventListener('click', preventLinks);
    import('docx-preview').then(({ renderAsync }) => {
      if (active) return renderAsync(blob, container, undefined, { renderAltChunks: false, useBase64URL: true });
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; container.remove(); frame.removeEventListener('click', preventLinks); };
  }, [blob, frame]);
  return failed ? <p role="alert">Не удалось отобразить документ Word. Можно скачать оригинал.</p> :
    <iframe title={name} sandbox="allow-same-origin" srcDoc={documentShell}
      onLoad={event => setFrame(event.currentTarget.contentDocument)} />;
}

function fileName(response: Response, url: string) {
  const header = response.headers.get('Content-Disposition') ?? '';
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header)?.[1];
  if (encoded) {
    try { return decodeURIComponent(encoded); } catch { /* use plain filename */ }
  }
  return /filename="([^"]+)"/i.exec(header)?.[1] ?? url.split('/').pop() ?? 'Документ';
}

interface Loaded { name: string; blob: Blob; objectUrl: string; text?: string }
function Preview({ url, close }: { url: string; close: () => void }) {
  const [file, setFile] = useState<Loaded>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl = '';
    async function load() {
      const response = await fetch(url, { signal: controller.signal });
      if (!response.ok) throw new Error(`Не удалось открыть файл (HTTP ${response.status}).`);
      const name = fileName(response, url);
      const blob = await response.blob();
      const limit = 512 * 1024;
      const text = /\.(txt|csv|json|md|xml|step|stp|log|yaml|yml)$/i.test(name)
        ? await blob.slice(0, limit).text() + (blob.size > limit ? '\n… Показаны первые 512 КБ.' : '') : undefined;
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(/\.pdf$/i.test(name) ? blob.slice(0, blob.size, 'application/pdf') : blob);
      setFile({ name, blob, objectUrl, text });
    }
    load().catch(e => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Ошибка чтения файла'); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [url]);
  return <WorkDialog title={file?.name ?? 'Просмотр файла'} className="file-preview" onClose={close}>
    <section className="preview-body">
      {error ? <p role="alert">{error}</p> : !file ? <p role="status">Загружаем файл…</p>
        : /\.pdf$/i.test(file.name) ? <iframe title={file.name} src={file.objectUrl} />
        : /\.docx$/i.test(file.name) ? <WordPage blob={file.blob} name={file.name} />
        : /\.(png|jpe?g|gif|webp|bmp)$/i.test(file.name) ? <img alt={file.name} src={file.objectUrl} />
        : file.text !== undefined ? <pre>{file.text}</pre>
        : <p>Для этого формата доступно скачивание оригинала.</p>}
    </section>
    <footer><a className="btn btn--primary" href={url} download={file?.name ?? true}>Скачать оригинал</a></footer>
  </WorkDialog>;
}
