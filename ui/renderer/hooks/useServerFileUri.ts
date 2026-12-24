import { useEffect, useState } from 'react';
import { buildServerUrl } from '../lib/comm';

/**
 * The file:// URI of a page the server ships (OBS can load it before Parcera is
 * up), or null until the server answers. Retries while it is starting.
 */
export function useServerFileUri(port: number, path: string): string | null {
  const [uri, setUri] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async () => {
      try {
        const res = await fetch(buildServerUrl(port, path));
        const data = res.ok ? await res.json() : null;
        if (active && typeof data?.file_uri === 'string' && data.file_uri) {
          setUri(data.file_uri);
          return;
        }
      } catch {
        // The server may still be starting up.
      }
      if (active) timer = setTimeout(() => void load(), 2000);
    };
    void load();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [port, path]);

  return uri;
}
