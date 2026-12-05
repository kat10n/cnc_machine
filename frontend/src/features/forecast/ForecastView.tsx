import type { ForecastOutput, MachineRisk, RunMode } from '../../api/types';
import { dateMsk, dateTimeMsk, decimal, probability } from '../../lib/format';
import { StateBlock } from '../../components/States';

function riskLabel(risk: MachineRisk, threshold: number | null) {
  if (risk.status === 'active_failure') return { text: 'Отказ', tone: 'danger' };
  if (risk.status === 'insufficient_data' || risk.probability === null)
    return { text: 'Недостаточно данных', tone: 'neutral' };
  if (threshold === null) return { text: 'Индекс ' + probability(risk.probability), tone: 'neutral' };
  return risk.probability >= threshold
    ? { text: 'Достигнут порог', tone: 'warn' }
    : { text: 'Ниже порога', tone: 'ok' };
}

export function ForecastView({ forecast, mode }: { forecast: ForecastOutput | null; mode: RunMode }) {
  if (!forecast) return <StateBlock title="Для этого расчёта прогноз отсутствует" />;

  const { alert_threshold: threshold, metrics } = forecast;
  return (
    <section className="card">
      <header className="card__head">
        <h2 className="card__title">Риск отказа на {forecast.horizon_hours} ч</h2>
        {mode === 'fixture' && <span className="small muted">Учебный прогноз</span>}
      </header>
      <div className="card__body forecast-body">
        <div className="risk-grid">
          {forecast.risks.map(risk => {
            const { text, tone } = riskLabel(risk, threshold);
            return (
              <article key={risk.machine_id} className="risk-card" aria-label={risk.machine_id}>
                <strong className="risk-card__id">{risk.machine_id}</strong>
                <span className={'badge badge--' + tone}>{text}</span>
              </article>
            );
          })}
        </div>
        <details className="details" key={forecast.context.run_id}>
          <summary className="details__summary">Данные прогноза</summary>
          <div className="details__body forecast-data">
            <dl>
              <dt>По состоянию на</dt><dd>{dateTimeMsk(forecast.context.as_of)}</dd>
              <dt>Модель расчёта</dt><dd>{forecast.model_version}</dd>
              <dt>Порог риска</dt><dd>{threshold === null ? 'Не задан' : probability(threshold)}</dd>
            </dl>
            {forecast.risks.map(risk => (
              <div key={risk.machine_id}>
                <strong>{risk.machine_id}</strong>
                {risk.probability !== null && (
                  <span title={String(risk.probability).replace('.', ',')}> · Индекс {probability(risk.probability)}</span>
                )}
                {risk.reason && <p>{risk.reason}</p>}
              </div>
            ))}
            {forecast.data_notes.length > 0 && <ul className="note-list">
              {forecast.data_notes.map(note => <li key={note}>{note}</li>)}
            </ul>}
            {metrics && <dl>
              <dt>{metrics.metric}</dt><dd>{decimal(metrics.value, 3)}</dd>
              <dt>Обучающая выборка</dt><dd>{metrics.training_rows}</dd>
              <dt>Проверочная выборка</dt><dd>{metrics.validation_rows}</dd>
              <dt>Период проверки</dt><dd>{dateMsk(metrics.validation_start)} — {dateMsk(metrics.validation_end)}</dd>
            </dl>}
            {forecast.feature_names.length > 0 && <p>Признаки модели · {forecast.feature_names.join(', ')}</p>}
          </div>
        </details>
      </div>
    </section>
  );
}
