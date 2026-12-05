import {useEffect, useReducer, useState} from 'react';

// Shapes sent by `utone-tuner gui` (src/utone_tuner/gui.py).

export interface Curve {
  freqs: number[];
  db: number[];
}

export interface Output {
  name: string;
  geq: string;
  target: 'full_range' | 'subwoofer';
}

export interface ApiStatus {
  connected: boolean;
  url: string | null;
  mixer: string | null;
  synced: boolean;
  error: string | null;
}

export interface Geq {
  target: string;
  gains_db: number[];
  bypass: boolean;
  curve_db: number[];
}

export type RunStatus = 'idle' | 'running' | 'waiting' | 'done' | 'cancelled' | 'error';
export type Step = 'prepare' | 'noise' | 'level' | 'measure' | 'optimize' | 'apply' | 'restore';

export interface Run {
  status: RunStatus;
  output: string | null;
  geq: string | null;
  positions: number;
  step: Step | null;
  iteration: number | null;
  position: number | null;
  prompt: {index: number; total: number} | null;
  level_dbfs: number | null;
  snr_db: number | null;
  before_rms_db: number | null;
  after_rms_db: number | null;
  applied_gains_db: number[] | null;
  kept: boolean | null;
  error: string | null;
  result_dir: string | null;
  started_at: number | null;
  finished_at: number | null;
}

export interface Iteration {
  iteration: number;
  gains_db?: number[];
  predicted?: Curve;
  measured?: Curve;
  rms_db?: number;
}

export interface Responses {
  noise: Curve | null;
  before: Curve | null;
  target: Curve | null;
  iterations: Iteration[];
}

export interface State {
  outputs: Output[];
  bands_hz: number[];
  grid_hz: number[];
  api: ApiStatus;
  geq: Record<string, Geq>;
  run: Run;
  responses: Responses;
}

type Message =
  | {type: 'state'; data: State}
  | {type: 'run'; data: Run}
  | {type: 'api'; data: ApiStatus}
  | {type: 'geq'; data: Geq}
  | {type: 'responses'; data: Responses}
  | {
      type: 'response';
      data:
        | {kind: 'noise' | 'before' | 'target'; data: Curve}
        | {kind: 'iteration'; data: Iteration};
    };

function reduce(state: State | null, msg: Message): State | null {
  if (msg.type === 'state') {
    return msg.data;
  }
  if (state === null) {
    return null;
  }
  switch (msg.type) {
    case 'run':
      return {...state, run: msg.data};
    case 'api':
      return {...state, api: msg.data};
    case 'geq':
      return {...state, geq: {...state.geq, [msg.data.target]: msg.data}};
    case 'responses':
      return {...state, responses: msg.data};
    case 'response': {
      const r = msg.data;
      if (r.kind !== 'iteration') {
        return {...state, responses: {...state.responses, [r.kind]: r.data}};
      }
      const others = state.responses.iterations.filter(it => it.iteration !== r.data.iteration);
      const iterations = [...others, r.data].sort((a, b) => a.iteration - b.iteration);
      return {...state, responses: {...state.responses, iterations}};
    }
  }
}

/** Connects to `/ws` and keeps the whole GUI state. Reconnects every 2 s while the server is away. */
export function useLive(): {state: State | null; isConnected: boolean} {
  const [state, dispatch] = useReducer(reduce, null);
  const [isConnected, setIsConnected] = useState(false);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let isClosed = false;

    function connect() {
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${location.host}/ws`);
      ws.onopen = () => setIsConnected(true);
      ws.onmessage = ev => dispatch(JSON.parse(ev.data) as Message);
      ws.onclose = () => {
        setIsConnected(false);
        if (!isClosed) {
          retry = setTimeout(connect, 2000);
        }
      };
    }

    connect();
    return () => {
      isClosed = true;
      clearTimeout(retry);
      ws?.close();
    };
  }, []);

  return {state, isConnected};
}

export async function post(path: string, body?: unknown): Promise<void> {
  const r = await fetch(path, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    const data = (await r.json().catch(() => null)) as {error?: string; detail?: unknown} | null;
    throw new Error(data?.error ?? `HTTP ${r.status}`);
  }
}
