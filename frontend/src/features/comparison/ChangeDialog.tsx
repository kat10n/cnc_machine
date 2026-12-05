import { useEffect, useRef, useState } from 'react';
import { api, errorText, newIdempotencyKey } from '../../api/client';
import type { RunRecord } from '../../api/types';
import { IconUpload } from '../../components/Icons';
import { WorkDialog } from '../../components/WorkDialog';
import { importChanges, loadStations, makeChangeFile, type ChangeRow, type Station } from './availability';

interface Props {
  parent: RunRecord;
  onCreated: (child: RunRecord) => void;
}

const submittingLabel = 'Отправляем изменения…';

function normalizeCode(value: string) {
  return value.trim().toLowerCase().replace(/м(?=\s*\d)/g, 'm').replace(/\s+/g, '');
}

export function ChangeDialog({ parent, onCreated }: Props) {
  const [view, setView] = useState<'manual' | 'review' | null>(null);
  const [stations, setStations] = useState<Map<string, Station> | null>(null);
  const [draft, setDraft] = useState(new Map<string, ChangeRow>());
  const [original, setOriginal] = useState<File | null>(null);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const pending = useRef<AbortController | null>(null);
  const key = useRef('');
  const canChange = ['completed', 'blocked', 'needs_engineer'].includes(parent.status);
  useEffect(() => () => pending.current?.abort(), []);

  const runTask = async (label: string, work: (signal: AbortSignal) => Promise<void>, errorView?: 'manual') => {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(label);
    setError('');
    try {
      await work(controller.signal);
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(errorText(reason));
        if (errorView) setView(errorView);
      }
    } finally {
      if (pending.current === controller) pending.current = null;
      if (!controller.signal.aborted) setBusy('');
    }
  };

  const getStations = async (signal: AbortSignal) => {
    if (stations) return stations;
    const catalog = await loadStations(parent, signal);
    signal.throwIfAborted();
    setStations(catalog);
    return catalog;
  };

  const manual = () => {
    setView('manual');
    if (!stations) void runTask('Загружаем справочник…', async signal => { await getStations(signal); });
  };

  const updateDraft = (next: Map<string, ChangeRow>, source: File | null = null) => {
    setDraft(next);
    setOriginal(source);
    key.current = newIdempotencyKey();
  };

  const upload = (files: File[]) => {
    if (!files.length) return;
    setView('review');
    setNotice('');
    void runTask('Читаем CSV…', async (signal) => {
      const catalog = await getStations(signal);
      const batch = await importChanges(files, catalog);
      signal.throwIfAborted();
      const next = new Map(draft);
      for (const [id, row] of batch) {
        if (row.available === catalog.get(id)!.available) next.delete(id);
        else next.set(id, row);
      }
      const rows = [...next.values()];
      if (rows.length) makeChangeFile(rows);
      updateDraft(next, !draft.size && files.length === 1 ? files[0]! : null);
      setNotice(files.map(file => file.name).join(', '));
    }, 'manual');
  };

  const toggle = (station: Station) => {
    const next = new Map(draft);
    if (next.has(station.id)) next.delete(station.id);
    else next.set(station.id, {id: station.id, available: !station.available, extra: {}});
    updateDraft(next);
    setError('');
    setNotice('');
  };

  const rows = [...draft.values()].sort((a, b) => a.id.localeCompare(b.id, 'ru', {numeric: true}));
  const machines = [...(stations?.values() ?? [])].filter(s => s.machine)
    .sort((a, b) => a.id.localeCompare(b.id, 'ru', {numeric: true}));
  const visible = machines.filter(s => normalizeCode(s.id).includes(normalizeCode(query)));
  const submit = () => {
    if (!rows.length) return;
    void runTask(submittingLabel, async signal => {
      const child = await api.recalculate(parent.run_id, {
        change: original ?? makeChangeFile(rows), idempotencyKey: key.current, signal,
      });
      if (!signal.aborted) onCreated(child);
    });
  };
  const pick = () => fileInput.current?.click();

  const uploadInput = (
    <input type="file" multiple accept=".csv,text/csv" ref={fileInput} hidden
      aria-label="CSV изменений доступности" disabled={!canChange || !!busy}
      onChange={event => {
        const files = Array.from(event.target.files ?? []);
        event.target.value = '';
        upload(files);
      }} />
  );

  return (
    <>
      {!view && uploadInput}
      <div className="shop-actions">
        <button type="button" className="accent-action" onClick={pick} disabled={!canChange || !!busy}>
          <IconUpload size={16} /> Загрузить CSV
        </button>
        <button type="button" className="shop-link" onClick={manual} disabled={!canChange || !!busy}>
          Указать вручную{draft.size > 0 && ' · ' + draft.size}
        </button>
      </div>
      {view && <WorkDialog className="shop-dialog" title={view === 'manual' ? 'Доступность станков' : 'Перед пересчётом'}
        onClose={() => {
          if (busy === submittingLabel) return;
          pending.current?.abort();
          pending.current = null;
          setBusy('');
          setView(null);
        }}>
        <div className="shop-body">
          {uploadInput}
          <p className="small muted">{parent.part_id} · {parent.revision}</p>
          <button className="shop-link" onClick={pick} disabled={!!busy}>Загрузить CSV</button>
          {busy && <p role="status">{busy}</p>}
          {error && <p className="field__error" role="alert">{error}</p>}
          {notice && <p className="shop-filenames">{notice}</p>}
          {view === 'manual' && stations && <>
            <label className="shop-search">Номер станка
              <input type="search" value={query} onChange={e => setQuery(e.target.value)}
                placeholder={machines[0] ? 'Например, ' + machines[0].id : undefined} />
            </label>
            <p id="shop-check-hint" className="small muted">Галочкой отмечены станки, доступные для расчёта.</p>
            <div className="shop-grid" role="group" aria-label="Станки" aria-describedby="shop-check-hint">
              {visible.map(s => (
                <label key={s.id} className="shop-check" data-changed={draft.has(s.id)}
                  title={s.catalogAvailable ? s.model : 'Недоступен по исходному справочнику'}>
                  <input type="checkbox" checked={draft.get(s.id)?.available ?? s.available}
                    onChange={() => toggle(s)} disabled={!!busy || !s.catalogAvailable} />
                  {s.id}
                </label>
              ))}
            </div>
            {!visible.length && <p>{query ? 'Станок с таким номером не найден.' : 'В справочнике нет станков.'}</p>}
            <p aria-live="polite">Изменено: {rows.length}</p>
            <button className="accent-action" disabled={!rows.length || !!busy}
              onClick={() => { setView('review'); setError(''); }}>Проверить изменения</button>
          </>}
          {view === 'manual' && !stations && !busy &&
            <button className="btn btn--secondary" onClick={manual}>Загрузить справочник ещё раз</button>}
          {view === 'review' && !busy && <>
            {rows.length > 0 ? <ul className="shop-review">{rows.map(row =>
              <li key={row.id}><b>{row.id}</b><span>{row.available ? 'Недоступен → Доступен' : 'Доступен → Недоступен'}</span></li>,
            )}</ul> : !error && <p>Доступность совпадает с текущим расчётом.</p>}
            <div className="shop-actions">
              <button className="accent-action" disabled={!rows.length} onClick={submit}>Пересчитать маршрут</button>
              <button className="shop-link" onClick={() => { setError(''); manual(); }}>Изменить вручную</button>
            </div>
          </>}
        </div>
      </WorkDialog>}
    </>
  );
}
