// 생성 폼의 화면 문구. 파라미터 이름(워크플로 JSON의 키)으로 찾고, 없으면 이름을 그대로 쓴다.
// 새 워크플로가 같은 이름(steps, cfg …)을 쓰면 문구가 그대로 따라온다.

export const LABELS: Record<string, string> = {
  prompt: '프롬프트', negative: '빼고 싶은 것', seed: '시드', steps: '스텝', cfg: 'CFG', sampler: '샘플러',
  scheduler: '스케줄러', width: '너비', height: '높이', batch_size: '장수', megapixels: '해상도 (MP)',
  duration: '길이 (초)', length: '프레임 수', fps: 'FPS', shift: '시프트', boundary_step: '전환 스텝',
  model: '체크포인트', text_encoder: '텍스트 인코더', lokr: 'LoKr', lora: 'LoRA', image_last: '끝 프레임',
};

export const HELP: Record<string, string> = {
  prompt: '앞에 쓴 내용일수록 강하게 반영됩니다. 위 칸을 채우면 이 모델이 잘 알아듣는 문장으로 합쳐 여기에 씁니다.',
  negative: '그리지 말았으면 하는 것. CFG가 1 근처면 효과가 거의 없습니다.',
  seed: '같은 시드 + 같은 설정 = 같은 그림. 마음에 든 그림을 조금씩 고칠 때 값을 고정하세요.',
  steps: '그림을 다듬는 횟수. 늘리면 정교해지고 느려집니다. 권장값을 넘기면 차이가 거의 없고, 증류 모델은 늘려도 소용없습니다.',
  cfg: '프롬프트를 얼마나 고집할지. 올리면 지시는 잘 따르지만 색이 과해지고 딱딱해집니다. 내리면 자연스럽지만 지시를 흘립니다.',
  sampler: '다듬는 방식. euler: 무난하고 안정적. dpmpp_2m: 더 선명. ancestral 계열: 시드를 고정해도 매번 조금씩 달라집니다.',
  scheduler: '스텝마다 얼마나 걷어낼지 배분. 모델 권장값이 보통 정답이고, karras는 적은 스텝에서 디테일이 낫습니다.',
  width: '클수록 디테일이 늘고 느려집니다. 모델이 배운 크기에서 많이 벗어나면 사람이 복제되거나 구도가 깨집니다.',
  height: '클수록 디테일이 늘고 느려집니다. 모델이 배운 크기에서 많이 벗어나면 사람이 복제되거나 구도가 깨집니다.',
  batch_size: '같은 설정으로 한 번에 여러 장. 시간은 장수에 거의 비례합니다.',
  megapixels: '영상 한 장면의 화소 수. 올리면 선명하지만 느리고 메모리를 많이 씁니다.',
  duration: '영상 길이. 길수록 오래 걸리고 뒤로 갈수록 흐트러지기 쉽습니다.',
  length: '영상 프레임 수. FPS로 나누면 길이(초)입니다.',
  fps: '초당 프레임. 모델이 배운 값에서 바꾸면 움직임 속도가 달라집니다.',
  shift: '노이즈를 걷어내는 곡선. 올리면 큰 구도·움직임이, 내리면 세부가 먼저 잡힙니다.',
  model: '같은 구조의 다른 가중치 파일. 모델 버전을 고릅니다.',
  lora: '특정 얼굴·화풍·의상을 덧입히는 작은 추가 모델. 비워 두면 쓰지 않습니다.',
  strength: '1 = 학습한 그대로. 올리면 특징이 진해지지만 과하면 얼굴이 뭉개지고 색이 탑니다. 여러 개를 쓸 땐 합을 1.5~2 안쪽으로.',
};

export function imageLabel(name: string, video: boolean) {
  return name === 'image' ? (video ? '시작 프레임' : '그림') : LABELS[name] ?? name;
}

// 프롬프트 구조. groups 안은 쉼표로, groups 사이는 마침표로 잇는다. 앞일수록 강하게 반영된다.
export interface PromptSchema { fields: { key: string; label: string; placeholder: string }[]; groups: string[][]; audio?: string }
export const PROMPT_SCHEMAS: Record<string, PromptSchema> = {
  still: {
    fields: [
      { key: 'subject', label: '인물·주제', placeholder: '갈색 단발 20대 여성, 주근깨' },
      { key: 'action', label: '행동·표정', placeholder: '우산을 접으며 뒤돌아봄, 옅은 미소' },
      { key: 'outfit', label: '옷차림·소품', placeholder: '젖은 베이지 트렌치코트' },
      { key: 'place', label: '장소·배경', placeholder: '비 오는 밤 골목, 네온 간판' },
      { key: 'camera', label: '구도·카메라', placeholder: '허리 위, 눈높이, 35mm' },
      { key: 'light', label: '빛·분위기', placeholder: '네온 역광, 젖은 바닥 반사' },
      { key: 'style', label: '화풍·질감', placeholder: '필름 사진, 약한 그레인' },
    ],
    groups: [['subject', 'action'], ['outfit'], ['place'], ['camera', 'light'], ['style']],
  },
  motion: {
    fields: [
      { key: 'scene', label: '장면', placeholder: '비 오는 골목에 선 여성' },
      { key: 'motion', label: '움직임', placeholder: '천천히 고개를 돌려 카메라를 본다' },
      { key: 'camera', label: '카메라', placeholder: '느린 돌리 인' },
    ],
    groups: [['scene'], ['motion'], ['camera']],
  },
};
PROMPT_SCHEMAS['motion-audio'] = {
  ...PROMPT_SCHEMAS.motion,
  fields: [...PROMPT_SCHEMAS.motion.fields, { key: 'audio', label: '소리', placeholder: '빗소리, 멀리 차 지나가는 소리' }],
  audio: 'audio',
};

export function compilePrompt(schema: PromptSchema, fields: Record<string, string>) {
  const sentences = schema.groups.map(keys => keys.map(k => fields[k]?.trim()).filter(Boolean).join(', ')).filter(Boolean);
  const body = sentences.map(s => /[.!?]$/.test(s) ? s : `${s}.`).join(' ');
  const audio = schema.audio && fields[schema.audio]?.trim();
  return audio ? `${body}${body ? '\n' : ''}Audio: ${audio}` : body;
}
