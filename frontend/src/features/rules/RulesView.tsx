import { useCallback, useState } from 'react';
import { api, errorCode, errorText, isAbort } from '../../api/client';

/** Вкладка «Правила» — вторичный поиск по нормативным правилам агента 1. */
export function RulesView({ runId }: { runId: string }) {
  const [question, setQuestion] = useState('');
  const [method, setMethod] = useState<'search' | 'alice'>('search');
  const [answer, setAnswer] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string | null; text: string } | null>(null);

  const ask = useCallback(async () => {
    const trimmed = question.trim();
    if (!trimmed || trimmed.length > 2000) return;
    setLoading(true);
    setError(null);
    try {
      const response = await api.askRuleQuestion(runId, { question: trimmed, method });
      setAnswer(response.answer ?? 'Ответ без текста.');
    } catch (askError) {
      if (isAbort(askError)) return;
      setError({ code: errorCode(askError), text: errorText(askError) });
    } finally {
      setLoading(false);
    }
  }, [question, method, runId]);

  return (
    <div className="card">
      <div className="card__head">
        <div>
          <div className="eyebrow">Вторичный экран</div>
          <h2 className="card__title" style={{ marginTop: 4 }}>
            Правила и основания
          </h2>
        </div>
      </div>
      <div className="card__body stack">
        <p className="small muted">
          Поиск по правилам агента 1. Режим «search» работает без внешних моделей и доступен
          офлайн; «alice» использует серверную конфигурацию.
        </p>
        <div className="field">
          <label className="field__label" htmlFor="rule-question">
            Вопрос
          </label>
          <textarea
            id="rule-question"
            className="input"
            style={{ height: 90, padding: 12, resize: 'vertical' }}
            value={question}
            maxLength={2000}
            placeholder="Например: какой допуск на диаметр отверстия H04?"
            onChange={(event) => setQuestion(event.target.value)}
          />
          <span className="field__hint">{question.length} / 2000</span>
        </div>
        <div className="row">
          <div className="segmented" role="group" aria-label="Метод поиска">
            <button
              type="button"
              className="segmented__item"
              aria-pressed={method === 'search'}
              onClick={() => setMethod('search')}
            >
              Поиск
            </button>
            <button
              type="button"
              className="segmented__item"
              aria-pressed={method === 'alice'}
              onClick={() => setMethod('alice')}
            >
              Alice
            </button>
          </div>
          <button
            type="button"
            className="btn btn--primary"
            disabled={!question.trim() || loading}
            onClick={() => void ask()}
          >
            {loading ? 'Ищем…' : 'Спросить'}
          </button>
        </div>

        {error ? (
          <div className="state-block state-block--danger">
            <div className="state-block__title">
              Ответ не получен {error.code ? <span className="chip">{error.code}</span> : null}
            </div>
            <p className="state-block__text">{error.text}</p>
          </div>
        ) : null}

        {answer ? (
          <div className="rationale" style={{ whiteSpace: 'pre-wrap' }}>
            {answer}
          </div>
        ) : null}
      </div>
    </div>
  );
}
