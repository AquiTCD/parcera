/** Every URL that goes into an OBS browser source, in one place. */
import React from 'react';
import type { SectionProps } from '../../sections/types';
import { useServerFileUri } from '../../../hooks/useServerFileUri';
import { buildServerUrl, DEFAULT_PORT } from '../../../lib/comm';
import { CopyUrlRow, Hint, SettingsCard } from '../fields';

export const ObsUrlsCard: React.FC<Pick<SectionProps, 'settings' | 'setStatus'>> = ({ settings, setStatus }) => {
  const port = settings.app?.port || DEFAULT_PORT;
  const frontendPort = settings.app?.frontend_port ?? port + 1;
  const avatarUri = useServerFileUri(port, '/config/obs-html-path');
  const commentsUri = useServerFileUri(port, '/config/obs-comments-html-path');
  const eventsUri = useServerFileUri(port, '/config/obs-events-html-path');

  /** The file:// page if the server gave one (it needs the port when not the default), else HTTP. */
  const source = (fileUri: string | null, page: string) =>
    fileUri
      ? port === DEFAULT_PORT ? fileUri : `${fileUri}?port=${port}`
      : buildServerUrl(port, `/config/${page}.html`);

  const urls = [
    {
      label: 'AI アバター',
      url: avatarUri ? `${avatarUri}?type=ai` : `http://localhost:${frontendPort}/?type=ai&obs=1`,
    },
    {
      label: 'あなたのアバター',
      url: avatarUri ? `${avatarUri}?type=user` : `http://localhost:${port}/config/obs.html?type=user`,
    },
    { label: 'コメント', url: source(commentsUri, 'obs-comments') },
    { label: 'イベント演出', url: source(eventsUri, 'obs-events') },
  ];

  return (
    <SettingsCard title="OBS に入れる URL" description="OBS の「ブラウザ」ソースに貼り付けます。">
      {urls.map((row) => (
        <CopyUrlRow key={row.label} {...row} setStatus={setStatus} />
      ))}
      <Hint>
        ローカルファイル（<code>file://</code>）の URL は、OBS を先に起動しても問題ありません。Parcera
        の起動・再起動時に自動で再接続します。
      </Hint>
    </SettingsCard>
  );
};
