import { useEffect, useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { FileInput } from '@astryxdesign/core/FileInput';
import { Text } from '@astryxdesign/core/Text';
import { VStack } from '@astryxdesign/core/VStack';
import { HStack } from '@astryxdesign/core/HStack';
import { acquireUrl, evictUrls, useCore } from '../../../core';
import { genForm, type ImageValue } from './genForm';

export function ImageInput({ name, label = name, image, error, disabled }: { name: string; label?: string; image?: ImageValue; error?: string; disabled: boolean }) {
  const { api } = useCore();
  const [preview, setPreview] = useState<{ image: ImageValue; url: string }>();
  useEffect(() => {
    if (!image) return;
    let active = true;
    if (image.file) {
      const url = URL.createObjectURL(image.file);
      setPreview({ image, url });
      return () => { active = false; URL.revokeObjectURL(url); };
    }
    if (image.ref) {
      const ref = image.ref;
      const lease = acquireUrl(`in:${ref}`, () => api(`/inputs/${ref.slice(6)}`, { raw: true }).then(r => r.blob()));
      void lease.promise.then(url => { if (active) setPreview({ image, url }); }).catch(() => {});
      return () => { active = false; lease.release(); };
    }
  }, [api, image]);
  useEffect(() => { evictUrls(); }, [preview, image]);
  const caption = image?.file ? `${image.file.name} · ${(image.file.size / 1024).toFixed(0)} KiB · 올리기 전`
    : image?.ref ? `기존 입력 ${image.ref.slice(6, 18)}…` : '';
  return <HStack gap={3} align="center" wrap="wrap">
    {image && preview?.image === image && <img src={preview.url} alt={`${label} 미리보기`}
      style={{ width: 96, height: 96, objectFit: 'contain', flexShrink: 0 }} />}
    <VStack gap={2} style={{ minWidth: 0, flex: '1 1 160px', overflowWrap: 'anywhere' }}>
      <FileInput label={label} accept="image/*" placeholder={caption ? '그림 바꾸기' : '그림 고르기'} value={image?.file ?? null}
        width="100%" isDisabled={disabled} aria-invalid={!!error} status={error ? { type: 'error', message: error } : undefined}
        onChange={file => genForm.setImage(name, file instanceof File ? { file } : {})} />
      {caption && <HStack gap={2} justify="between" wrap="wrap">
        <Text size="sm">{caption}</Text>
        <Button type="button" label="지우기" aria-label={`${label} 지우기`} size="sm" variant="secondary" isDisabled={disabled}
          onClick={() => genForm.setImage(name, {})} />
      </HStack>}
    </VStack>
  </HStack>;
}
