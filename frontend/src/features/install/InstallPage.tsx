import { useEffect } from 'react';

export function installUrl(open: boolean) {
  const url = new URL(window.location.href);
  if (open) url.searchParams.set('page', 'install');
  else url.searchParams.delete('page');
  return url.href;
}

export function InstallPage() {
  useEffect(() => { document.title = 'Установка приложения — ЧПУ.Технолог'; }, []);
  const files = import.meta.env.BASE_URL + 'downloads/';
  const server = window.location.origin;
  return <>
    <header className="app-mast"><div className="mast-inner">
      <a className="mast-download" href={installUrl(false)}>← Рабочее место</a>
    </div></header>
    <main className="install-page bench">
      <h1>Установка приложения</h1>
      <p>Подключите компьютер к сети сервера ЧПУ.Технолог. Адрес этого рабочего места — <code>{server}</code>.</p>
      <div className="install-options">
        <section className="board-block"><h2>Windows</h2>
          <p>Запустите установщик и выберите, где выполнять расчёт. Для подключения к серверу введите адрес рабочего места. Для расчёта на этом компьютере выберите установку локальных служб.</p>
          <a className="btn btn--primary" download href={files + 'CNC-Assistant-Setup.exe'}>Скачать установщик (.exe)</a>
        </section>
        <section className="board-block"><h2>Linux x86-64</h2>
          <p>Скачайте архив. В терминале из папки загрузки выполните команды. Для запуска понадобится <code>xdg-open</code>.</p>
          <pre><code>{`mkdir -p cnc-webui\ntar -xzf CNC-Assistant-WebUI-Linux.tar.gz -C cnc-webui\nbash cnc-webui/install-webui.sh '${server}'`}</code></pre>
          <a className="btn btn--primary" download href={files + 'CNC-Assistant-WebUI-Linux.tar.gz'}>Скачать архив (.tar.gz)</a>
        </section>
      </div>
    </main>
  </>;
}
