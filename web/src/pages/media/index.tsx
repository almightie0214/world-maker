import { useContext } from 'react';
import { RouteContext } from '../../nav/route';
import Generate from './Generate';

export default function Media() {
  const view = useContext(RouteContext)?.view.id;
  return <Generate key={view} menu={view === 'clip' ? 'video' : 'image'} />;
}
