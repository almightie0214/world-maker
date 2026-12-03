import { isValidElement } from 'react';
import { describe, expect, it } from 'vitest';
import { menus } from './menus';

describe('메뉴 목록', () => {
  it('초기 메뉴와 보기를 한 목록에 선언한다', () => {
    expect(menus.map(({ id, label, mobile, views }) => ({
      id, label, mobile,
      views: views.map(({ id: viewId, label: viewLabel }) => [viewId, viewLabel]),
    }))).toEqual([
      { id: 'media', label: '만들기', mobile: true, views: [['media', '그림'], ['clip', '영상'], ['video', '키프레임 영상'], ['train', '학습']] },
      { id: 'results', label: '결과', mobile: true, views: [['outputs', '작업물'], ['trash', '휴지통']] },
      { id: 'characters', label: '캐릭터', mobile: true, views: [['list', '목록']] },
      { id: 'worlds', label: '세계', mobile: true, views: [['worlds', '세계']] },
      { id: 'sessions', label: '세션', mobile: true, views: [['sessions', '세션']] },
    ]);
    expect(menus.find(menu => menu.id === 'characters')?.views[0].param).toBe(true);
    expect(new Set(menus.map(({ id }) => id)).size).toBe(menus.length);
    for (const menu of menus) {
      expect(isValidElement(menu.icon)).toBe(true);
      expect(new Set(menu.views.map(({ id }) => id)).size).toBe(menu.views.length);
      for (const view of menu.views) expect(view.load).toBeTypeOf('function');
    }
  });
});
