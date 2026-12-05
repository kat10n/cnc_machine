import { useEffect, useRef, useState } from 'react';
import { api, errorCode, errorText, isAbort } from '../../api/client';
import type { Rule, RuleQuestionAnswer, RulesOutput } from '../../api/types';
import { SourceLink } from '../../components/SourceLink';
import { StateBlock } from '../../components/States';

function Clauses({ runId, rules }: { runId: string; rules: Rule[] }) {
  return (
    <div className="stack">
      {rules.map((rule) => (
        <div className="rationale" key={rule.rule_id}>
          <div className="row">
            <strong>{rule.rule_id}</strong>
            <SourceLink runId={runId} source={rule.source} />
          </div>
          <p>{rule.quote}</p>
          <p className="small muted">{rule.applies_to}</p>
        </div>
      ))}
    </div>
  );
}

export function RulesView({ runId, rules }: { runId: string; rules?: RulesOutput | null }) {
  const [question, setQuestion] = useState('');
  const [method, setMethod] = useState<'search' | 'alice'>('search');
  const [answer, setAnswer] = useState<RuleQuestionAnswer | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string | null; text: string } | null>(null);

  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  const ask = async () => {
    const trimmed = question.trim();
    if (!trimmed || trimmed.length > 2000 || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setLoading(true);
    setError(null);
    setAnswer(null);
    try {
      const { question_answer: result } = await api.askRuleQuestion(
        runId, { question: trimmed, method }, request.signal,
      );
      if (result) setAnswer(result);
      else setError({ code: null, text: 'Сервер не вернул результат поиска.' });
    } catch (askError) {
      if (isAbort(askError)) return;
      setError({ code: errorCode(askError), text: errorText(askError) });
    } finally {
      pending.current = null;
      setLoading(false);
    }
  };

  return (
    <div className="card">
      <div className="card__head">
        <div>
          <h2 className="card__title">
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
            placeholder="Например, в каком порядке проверяется доступность станков?"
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

        {answer?.status === 'answered' ? <Clauses runId={runId} rules={answer.matches} /> : null}
        {answer && answer.status !== 'answered' ? (
          <StateBlock
            title={answer.status === 'no_answer' ? 'Подходящие пункты не найдены' : 'Поиск недоступен'}
            text={answer.note}
          />
        ) : null}
        {rules?.rules.length ? (
          <details>
            <summary>Правила, принятые в расчёте ({rules.rules.length})</summary>
            <Clauses runId={runId} rules={rules.rules} />
          </details>
        ) : null}
        {rules?.pending_rules.length ? (
          <details>
            <summary>Требуют инженерной сверки ({rules.pending_rules.length})</summary>
            <Clauses runId={runId} rules={rules.pending_rules} />
          </details>
        ) : null}
      </div>
    </div>
  );
}
