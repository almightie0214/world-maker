import { createElement, type ComponentType, type ReactNode } from 'react';

export type ViewDef = {
  id: string;
  label: string;
  param?: boolean;
  load: () => Promise<{ default: ComponentType }>;
};

export type MenuDef = {
  id: string;
  label: string;
  icon: ReactNode;
  views: ViewDef[];
  mobile: boolean;
};

function icon(path: string): ReactNode {
  return createElement(
    'svg',
    {
      viewBox: '0 0 24 24',
      width: 20,
      height: 20,
      fill: 'none',
      stroke: 'currentColor',
      strokeWidth: 1.5,
      strokeLinecap: 'round',
      strokeLinejoin: 'round',
      'aria-hidden': true,
      focusable: false,
    },
    createElement('path', { d: path }),
  );
}

export const menus: MenuDef[] = [
  {
    id: 'media',
    label: '만들기',
    icon: icon('M12 5v14M5 12h14'),
    mobile: true,
    views: [
      { id: 'media', label: '그림', load: () => import('../pages/media') },
      { id: 'clip', label: '영상', load: () => import('../pages/media') },
      { id: 'video', label: '키프레임 영상', load: () => import('../pages/media/video/KeyframeVideo') },
      { id: 'train', label: '학습', load: () => import('../pages/media/train/Train') },
    ],
  },
  {
    id: 'results',
    label: '결과',
    icon: icon('M4 4h16v16H4zM4 16l5-5 4 4 3-3 4 4M8 8h.01'),
    mobile: true,
    views: [
      { id: 'outputs', label: '작업물', load: () => import('../pages/results/Outputs') },
      { id: 'trash', label: '휴지통', load: () => import('../pages/results/Trash') },
    ],
  },
  {
    id: 'characters',
    label: '캐릭터',
    icon: icon('M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M5 21v-2a7 7 0 0 1 14 0v2'),
    mobile: true,
    views: [
      { id: 'list', label: '목록', param: true, load: () => import('../pages/characters/Characters') },
    ],
  },
  {
    id: 'worlds',
    label: '세계',
    icon: icon('M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M3 12h18M12 3a18 18 0 0 1 0 18 18 18 0 0 1 0-18'),
    mobile: true,
    views: [
      { id: 'worlds', label: '세계', load: () => import('../pages/worlds/Worlds') },
    ],
  },
  {
    id: 'sessions',
    label: '세션',
    icon: icon('M12 8v4l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0'),
    mobile: true,
    views: [
      { id: 'sessions', label: '세션', load: () => import('../pages/sessions') },
    ],
  },
];
