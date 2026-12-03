import Sessions from './Sessions';
import { useSessions } from './useSessions';

export default function SessionsPage() {
  const data = useSessions();
  return <Sessions data={data} />;
}
