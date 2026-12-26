import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent } from 'react';
import { IconButton, Tooltip, Typography } from '@mui/material';
import { Pause, Play, Volume2 } from 'lucide-react';
import { api, errorMessage } from './api';

const BAR_COUNT = 64;

function waveformFromBuffer(buffer: AudioBuffer): number[] {
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, index) => buffer.getChannelData(index));
  const samplesPerBar = Math.max(1, Math.floor(buffer.length / BAR_COUNT));
  return Array.from({ length: BAR_COUNT }, (_, bar) => {
    const start = bar * samplesPerBar;
    const end = Math.min(buffer.length, start + samplesPerBar);
    let energy = 0;
    let count = 0;
    for (const channel of channels) {
      for (let index = start; index < end; index += 1) {
        energy += channel[index] * channel[index];
        count += 1;
      }
    }
    return Math.max(0.08, Math.min(1, Math.sqrt(energy / Math.max(count, 1)) * 3.6));
  });
}

function clock(seconds: number) {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}

export function AudioWavePlayer({ src }: { src: string }) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [audioUrl, setAudioUrl] = useState('');
  const [waveform, setWaveform] = useState<number[]>([]);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    let objectUrl = '';
    let audioContext: AudioContext | undefined;
    setAudioUrl('');
    setWaveform([]);
    setCurrentTime(0);
    setDuration(0);
    setPlaying(false);
    setLoading(true);
    setError('');

    void (async () => {
      try {
        const response = await api.get<ArrayBuffer>(src, { responseType: 'arraybuffer', signal: controller.signal });
        if (!active) return;
        const bytes = response.data;
        const responseContentType = response.headers['content-type'];
        objectUrl = URL.createObjectURL(new Blob([bytes], {
          type: typeof responseContentType === 'string' ? responseContentType : 'audio/wav',
        }));
        setAudioUrl(objectUrl);
        try {
          audioContext = new AudioContext();
          const decoded = await audioContext.decodeAudioData(bytes.slice(0));
          if (active) {
            setWaveform(waveformFromBuffer(decoded));
            setDuration(decoded.duration);
          }
        } catch {
          if (active) setError('Waveform preview is unavailable for this recording. Playback is still available.');
        } finally {
          if (audioContext && audioContext.state !== 'closed') await audioContext.close().catch(() => undefined);
        }
      } catch (loadError) {
        if (active && !controller.signal.aborted) setError(errorMessage(loadError));
      } finally {
        if (active) setLoading(false);
      }
    })();

    return () => {
      active = false;
      controller.abort();
      if (audioContext && audioContext.state !== 'closed') void audioContext.close().catch(() => undefined);
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [src]);

  function seek(event: ReactMouseEvent<HTMLDivElement> | ReactKeyboardEvent<HTMLDivElement>) {
    const audio = audioRef.current;
    if (!audio || !duration) return;
    if ('clientX' in event) {
      const bounds = event.currentTarget.getBoundingClientRect();
      const progress = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
      audio.currentTime = progress * duration;
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight' || event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      if (event.key === 'Home') audio.currentTime = 0;
      else if (event.key === 'End') audio.currentTime = duration;
      else audio.currentTime = Math.max(0, Math.min(duration, audio.currentTime + (event.key === 'ArrowRight' ? 5 : -5)));
    }
  }

  async function togglePlayback() {
    const audio = audioRef.current;
    if (!audio || loading) return;
    if (audio.paused) {
      try { await audio.play(); } catch (playError) { setError(errorMessage(playError)); }
    } else audio.pause();
  }

  const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0;
  return <div className="audio-wave-player">
    {audioUrl && <audio ref={audioRef} src={audioUrl} preload="metadata"
      onTimeUpdate={event => setCurrentTime(event.currentTarget.currentTime)}
      onLoadedMetadata={event => setDuration(event.currentTarget.duration || 0)}
      onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
      onEnded={() => setPlaying(false)} />}
    <Tooltip title={playing ? 'Pause recording' : 'Play recording'}>
      <span><IconButton className="audio-wave-play" aria-label={playing ? 'Pause recording' : 'Play recording'}
        disabled={loading || !audioUrl} onClick={() => void togglePlayback()}>
        {playing ? <Pause size={18} fill="currentColor" /> : <Play size={18} fill="currentColor" />}
      </IconButton></span>
    </Tooltip>
    <div className="audio-wave-main">
      <div className="audio-wave-track" role="slider" tabIndex={audioUrl ? 0 : -1}
        aria-label="Recording position" aria-valuemin={0} aria-valuemax={Math.round(duration)}
        aria-valuenow={Math.round(currentTime)} aria-valuetext={`${clock(currentTime)} of ${clock(duration)}`}
        onClick={seek} onKeyDown={seek}>
        {waveform.length ? waveform.map((level, index) => <span key={index}
          className={index / waveform.length <= progress ? 'is-played' : ''}
          style={{ height: `${Math.max(10, Math.round(level * 100))}%` }} />)
          : <span className="audio-wave-placeholder" />}
      </div>
      <div className="audio-wave-footer">
        <span>{loading ? 'Loading recording…' : playing ? 'Playing recording' : 'Recording'}</span>
        <span>{clock(currentTime)} <i>/</i> {clock(duration)}</span>
      </div>
      {!!error && <Typography className="audio-wave-error" variant="caption">{error}</Typography>}
    </div>
    <Volume2 className="audio-wave-volume" size={17} aria-hidden="true" />
  </div>;
}
