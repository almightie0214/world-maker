import { useRef, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { CheckboxList, CheckboxListItem } from '@astryxdesign/core/CheckboxList';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { HStack } from '@astryxdesign/core/HStack';
import { Text } from '@astryxdesign/core/Text';
import { Failure } from '../../ui/status';
import { Dialog } from '@astryxdesign/core/Dialog';
import { useCore } from '../../core';
import { message, type Models, type Session } from './types';

export function ChangeModels({ session, models, close, refresh }: {
  session: Session; models: Models; close: () => void; refresh: () => Promise<void>;
}) {
  const { api, toast } = useCore();
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState<string>();
  const submit = async () => {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(undefined);
    try {
      await api('/jobs', { method: 'POST', body: { kind: 'session.change_models', params: { session_id: session.id, bundles: selected } } });
      toast('모델 바꾸기 접수됨'); close(); void refresh();
    } catch (cause) { setError(message(cause)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Dialog isOpen onOpenChange={() => { if (!inFlight.current) close(); }} purpose="form" aria-label={`${session.name} · 모델 바꾸기`} padding={4}>
    <form onSubmit={event => { event.preventDefault(); void submit(); }}>
      <FormLayout>
        <Heading level={3}>{session.name} · 모델 바꾸기</Heading>
        <CheckboxList label="모델 묶음" value={selected} onChange={setSelected} isDisabled={busy}>
          {Object.keys(models.bundles).map(name => <CheckboxListItem key={name} label={name} value={name} />)}
        </CheckboxList>
        <Text>고른 묶음 전체를 갖춥니다. 이미 있는 파일은 다시 받지 않습니다.</Text>
        {error && <Failure message={error} />}
        <HStack gap={2} wrap="wrap"><Button label="닫기" isDisabled={busy} onClick={close} />
          <Button label="모델 바꾸기" type="submit" isLoading={busy} /></HStack>
      </FormLayout>
    </form>
  </Dialog>;
}
