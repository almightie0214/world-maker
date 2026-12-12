import { useCallback, useEffect, useRef, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Selector } from '@astryxdesign/core/Selector';
import { Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { VStack } from '@astryxdesign/core/VStack';
import { useCore, useResource } from '../../../../core';
import { Failure, Loading } from '../../../../ui/status';

export interface ChatMessage { role: 'user' | 'assistant'; content: string }
interface ChatStatus { url: string; ok: boolean; version?: string; error?: string }
interface ChatReply { model: string; quant: string; created: boolean; reply: string }

/** 내보낸 GGUF 양자화 목록(model-<quant>.gguf → <quant>). */
export const exportedQuants = (exports: string[] | undefined) =>
  (exports ?? []).map(name => /^model-(.+)\.gguf$/.exec(name)?.[1]).filter((quant): quant is string => !!quant);

/**
 * 학습 런의 GGUF를 서버 쪽 Ollama에 올려 대화해 본다. 대화 기록은 화면에만 있고 서버에 남지 않는다.
 * 첫 메시지는 GGUF 등록 때문에 오래 걸릴 수 있다.
 */
export function CharacterChat({ pack, run, exports, onClose }: { pack: string; run: string; exports: string[]; onClose: () => void }) {
  const { api, events } = useCore();
  const loadStatus = useCallback(() => api<ChatStatus>('/character-chat'), [api]);
  const status = useResource('factory:character-chat', loadStatus, [], events);
  const quants = exportedQuants(exports);
  const [chosen, setQuant] = useState('');
  const quant = quants.includes(chosen) ? chosen : quants[0] ?? '';
  const [system, setSystem] = useState('');
  const [draft, setDraft] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [note, setNote] = useState<string>();
  const pending = useRef(false);
  const generation = useRef(0);
  // 다른 런·양자화로 바꾸면 대화를 새로 시작한다.
  useEffect(() => { generation.current++; setMessages([]); setError(undefined); setNote(undefined); }, [pack, run, quant]);
  const send = async () => {
    const text = draft.trim();
    if (!text || !quant || pending.current) return;
    pending.current = true; setBusy(true); setError(undefined);
    const mine = generation.current;
    const next: ChatMessage[] = [...messages, { role: 'user', content: text }];
    setMessages(next); setDraft('');
    try {
      const got = await api<ChatReply>(`/packs/${encodeURIComponent(pack)}/runs/${encodeURIComponent(run)}/chat`, {
        method: 'POST', body: { quant, messages: next, ...(system.trim() ? { system } : {}) },
      });
      if (generation.current !== mine) return;
      setMessages([...next, { role: 'assistant', content: got.reply }]);
      setNote(got.created ? `Ollama에 ${got.model} 모델을 등록했습니다.` : undefined);
    } catch (reason) {
      if (generation.current !== mine) return;
      // 실패한 질문은 대화에서 빼고 입력칸으로 돌려준다.
      setMessages(messages); setDraft(text);
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally { pending.current = false; setBusy(false); }
  };
  const ready = !!status.data?.ok && !!quant;
  return <Card><section aria-label="캐릭터 대화 테스트"><VStack gap={4}>
    <HStack gap={2} wrap="wrap" align="center" justify="between">
      <Heading level={2}>대화 테스트 · {run}</Heading>
      <Button label="닫기" size="sm" onClick={onClose} />
    </HStack>
    {status.error ? <Failure message={`Ollama 상태 읽기 실패: ${status.error.message}`} onRetry={() => void status.refresh()} />
      : !status.data ? <Loading label="Ollama 연결을 확인하는 중…" />
      : status.data.ok ? <Text role="status">{`Ollama ${status.data.version ?? ''} 연결됨 (${status.data.url})`}</Text>
      : <Failure message={`${status.data.error ?? 'Ollama에 닿지 않습니다.'} — 서버 컴퓨터에서 ollama serve를 켜거나 WORLD_MAKER_OLLAMA_URL을 설정하세요.`}
        onRetry={() => void status.refresh()} />}
    <HStack gap={2} wrap="wrap">
      <Selector label="GGUF" value={quant} options={quants} onChange={setQuant} isDisabled={busy || !quants.length} />
    </HStack>
    <TextArea label="시스템 프롬프트 (선택)" rows={2} value={system} onChange={setSystem} isDisabled={busy}
      placeholder="비우면 학습한 그대로 답합니다." />
    <section aria-label="대화 기록"><VStack gap={2}>
      {messages.length ? messages.map((message, index) => <HStack key={index} gap={2} align="start">
        <Badge label={message.role === 'user' ? '나' : '캐릭터'} variant={message.role === 'user' ? undefined : 'success'} />
        <Text>{message.content}</Text>
      </HStack>) : <Text>캐릭터에게 말을 걸어 보세요. 첫 답은 GGUF 등록 때문에 오래 걸릴 수 있습니다.</Text>}
      {busy && <Loading label="캐릭터가 답하는 중…" />}
    </VStack></section>
    {note && <Text role="status">{note}</Text>}
    {error && <Failure message={error} />}
    <form onSubmit={event => { event.preventDefault(); void send(); }}><VStack gap={2}>
      <TextArea label="메시지" rows={3} value={draft} onChange={setDraft} isDisabled={busy} />
      <HStack gap={2}>
        <Button label="보내기" type="submit" variant="primary" isDisabled={busy || !ready || !draft.trim()} />
        <Button label="대화 지우기" type="button" isDisabled={busy || !messages.length}
          onClick={() => { generation.current++; setMessages([]); setError(undefined); setNote(undefined); }} />
      </HStack>
    </VStack></form>
  </VStack></section></Card>;
}
