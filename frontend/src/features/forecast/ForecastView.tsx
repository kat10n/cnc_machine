import type { ForecastOutput, RunMode } from '../../api/types';
import { dateMsk, dateTimeMsk, decimal, percent, probability } from '../../lib/format';
import { IconAlert, IconInfo } from '../../components/Icons';
import { StateBlock } from '../../components/States';

const isFixture = (mode: RunMode) => mode === 'fixture';

function statusText(risk: ForecastOutput['risks'][number]): string {
  if (risk.status === 'active_failure') return 'Активный отказ';
  if (risk.status === 'insufficient_data') return 'Недостаточно данных';
  return 'Оценка модели';
}

export function ForecastView({
  forecast,
  mode,
}: {
  forecast: ForecastOutput | null;
  mode: RunMode;
}) {
  if (!forecast) {
    return (
      <StateBlock
        title="Прогноз не рассчитан"
        text="Ответ запуска не содержит прогноза. Для рабочего комплекта проверьте роль 6 на стенде; для учебного — режим расчёта."
      />
    );
  }

  const threshold = forecast.alert_threshold;

  return (
    <div className="stack">
      <div className="card">
        <div className="card__head">
          <div>
            <div className="eyebrow">{isFixture(mode) ? 'Учебный прогноз' : 'Прогноз агента 6'}</div>
            <h2 className="card__title" style={{ marginTop: 4 }}>
              Риск отказа на {forecast.horizon_hours} ч
            </h2>
          </div>
          <span className="spacer" />
          <div className="row small muted" style={{ gap: 16 }}>
            <span title="Момент среза данных">Срез: {dateTimeMsk(forecast.context.as_of)}</span>
            <span>Горизонт: {forecast.horizon_hours} ч</span>
            <span>Модель: {forecast.model_version}</span>
            {threshold !== null ? <span>Порог: {probability(threshold)}</span> : null}
          </div>
        </div>
        <div className="card__body">
          <div className="ri risk-grid">
            {forecast.risks.map((risk) => {
              const value = risk.probability;
              const estimate = risk.status === 'estimated' && value !== null;
              return (
                <article
                  key={risk.machine_id}
                  className={`risk-card${
                    risk.status === 'active_failure'
                      ? ' risk-card--active'
                      : risk.status === 'insufficient_data'
                        ? ' risk-card--insufficient'
                        : ''
                  }`}
                >
                  <div className="risk-card__head">
                    <span className="risk-card__id">{risk.machine_id}</span>
                    {risk.status === 'active_failure' ? (
                      <span className="badge badge--danger">
                        <IconAlert size={11} /> Активный отказ
                      </span>
                    ) : risk.status === 'insufficient_data' ? (
                      <span className="badge badge--neutral">Недостаточно данных</span>
                    ) : (
                      <span className="badge badge--ok">Оценка модели</span>
                    )}
                  </div>

                  {estimate ? (
                    <>
                      <div className="risk-card__value">
                        <span className="risk-card__number">{probability(value)}</span>
                        <span className="risk-card__scale">из 1,00 · {percent(value)}</span>
                      </div>
                      <div
                        className="risk-bar"
                        role="img"
                        aria-label={`Индекс риска ${probability(value)} из 1`}
                      >
                        <span
                          className="risk-bar__fill"
                          style={{ width: `${Math.min(100, (value ?? 0) * 100)}%` }}
                        />
                        {threshold !== null ? (
                          <span
                            className="risk-bar__threshold"
                            style={{ left: `${Math.min(100, threshold * 100)}%` }}
                            title={`Порог оповещения ${probability(threshold)}`}
                          />
                        ) : null}
                      </div>
                    </>
                  ) : (
                    <div className="risk-card__value">
                      <span className="risk-card__number muted">—</span>
                      <span className="risk-card__scale">{statusText(risk)}</span>
                    </div>
                  )}

                  <p className="risk-card__reason">
                    {risk.reason ?? 'Наблюдаемые признаки не переданы.'}
                  </p>
                </article>
              );
            })}
          </div>

          <p className="small muted" style={{ marginTop: 16 }}>
            <IconInfo size={13} /> Доступность станков из сменного CSV показывается отдельно от
            индекса: машина может быть исключена при низком риске. Сравнение риска между двумя
            пригодными станками — в обосновании планировщика на вкладке «Маршрут».
          </p>
        </div>
      </div>

      {forecast.data_notes.length || forecast.metrics ? (
        <div className="card">
          <div className="card__body stack--tight" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {forecast.data_notes.length ? (
              <details className="details">
                <summary className="details__summary">Пояснения по данным</summary>
                <div className="details__body">
                  <ul className="note-list">
                    {forecast.data_notes.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                  </ul>
                </div>
              </details>
            ) : null}

            {forecast.metrics ? (
              <details className="details">
                <summary className="details__summary">Проверочные метрики модели</summary>
                <div className="details__body">
                  <div className="kv">
                    <span className="kv__key">Метрика</span>
                    <span className="kv__value mono">
                      {forecast.metrics.metric} = {decimal(forecast.metrics.value, 3)}
                    </span>
                    <span className="kv__key">Обучающих строк</span>
                    <span className="kv__value mono">{forecast.metrics.training_rows}</span>
                    <span className="kv__key">Проверочных строк</span>
                    <span className="kv__value mono">{forecast.metrics.validation_rows}</span>
                    <span className="kv__key">Период проверки</span>
                    <span className="kv__value mono">
                      {dateMsk(forecast.metrics.validation_start)} —{' '}
                      {dateMsk(forecast.metrics.validation_end)}
                    </span>
                  </div>
                  <p className="small muted" style={{ marginTop: 8 }}>
                    Метрика относится только к указанному периоду и данным.
                  </p>
                </div>
              </details>
            ) : null}

            {forecast.feature_names.length ? (
              <details className="details">
                <summary className="details__summary">Признаки модели</summary>
                <div className="details__body">
                  <span className="chips">
                    {forecast.feature_names.map((name) => (
                      <span key={name} className="chip">
                        {name}
                      </span>
                    ))}
                  </span>
                </div>
              </details>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
