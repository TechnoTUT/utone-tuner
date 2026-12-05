import {useEffect, useState} from 'react';
import {Banner} from '@astryxdesign/core/Banner';
import {Button} from '@astryxdesign/core/Button';
import {Card} from '@astryxdesign/core/Card';
import {Dialog, DialogHeader} from '@astryxdesign/core/Dialog';
import {Icon} from '@astryxdesign/core/Icon';
import {HStack, Layout, LayoutContent, LayoutHeader, LayoutPanel, VStack} from '@astryxdesign/core/Layout';
import {MetadataList, MetadataListItem} from '@astryxdesign/core/MetadataList';
import {NumberInput} from '@astryxdesign/core/NumberInput';
import {Selector} from '@astryxdesign/core/Selector';
import {StatusDot} from '@astryxdesign/core/StatusDot';
import {Heading, Text} from '@astryxdesign/core/Text';
import {TopNav, TopNavHeading} from '@astryxdesign/core/TopNav';
import {MoonIcon, PlayIcon, StopIcon, SunIcon} from '@heroicons/react/24/outline';
import {GeqChart} from './GeqChart';
import {ResponseChart} from './ResponseChart';
import {post, useLive} from './live';
import type {Run, State} from './live';

type Mode = 'light' | 'dark';
type Variant = 'success' | 'warning' | 'error' | 'accent' | 'neutral';

const STEP_LABELS: Record<string, string> = {
  prepare: 'ミキサーを準備',
  noise: '暗騒音を測定',
  level: 'テストの音量を決定',
  measure: '測定',
  optimize: 'ゲインを計算',
  apply: 'GEQ に反映',
  restore: '後片付け',
};

const STATUS: Record<Run['status'], {label: string; variant: Variant}> = {
  idle: {label: '待機中', variant: 'neutral'},
  running: {label: '実行中', variant: 'accent'},
  waiting: {label: 'マイク待ち', variant: 'warning'},
  done: {label: '完了', variant: 'success'},
  cancelled: {label: '中止', variant: 'neutral'},
  error: {label: 'エラー', variant: 'error'},
};

function isActive(run: Run): boolean {
  return run.status === 'running' || run.status === 'waiting';
}

function db(v: number | null, unit = 'dB'): string {
  return v === null ? '-' : `${v.toFixed(1)} ${unit}`;
}

function stepText(run: Run): string {
  if (!run.step) {
    return '-';
  }
  let text = STEP_LABELS[run.step] ?? run.step;
  if (run.iteration && ['optimize', 'apply', 'measure'].includes(run.step) && run.before_rms_db !== null) {
    text = `補正 ${run.iteration} 回目: ${text}`;
  }
  if (run.step === 'measure' && run.positions > 1 && run.position !== null) {
    text += ` (位置 ${run.position + 1}/${run.positions})`;
  }
  return text;
}

function Status({variant, label}: {variant: Variant; label: string}) {
  return (
    <HStack gap={2} vAlign="center">
      <StatusDot variant={variant} label={label} isPulsing={variant === 'accent'} />
      <Text type="supporting" color="secondary">
        {label}
      </Text>
    </HStack>
  );
}

function Header({state, isConnected, mode, onToggleMode}: {
  state: State | null;
  isConnected: boolean;
  mode: Mode;
  onToggleMode: () => void;
}) {
  const api = state?.api;
  const apiStatus: {variant: Variant; label: string} = !isConnected
    ? {variant: 'error', label: 'GUI サーバー未接続'}
    : !api?.connected
      ? {variant: 'error', label: 'soundcraft-api 未接続'}
      : api.synced
        ? {variant: 'success', label: 'Ui12 接続中'}
        : {variant: 'warning', label: 'Ui12 を探しています'};
  return (
    <TopNav
      label="utone-tuner"
      heading={
        <TopNavHeading
          logo={
            <img
              src={mode === 'dark' ? '/logo_dark.svg' : '/logo.svg'} alt="TechnoTUT"
              style={{height: 'calc(var(--size-element-lg) * 4 / 3)', width: 'auto', maxWidth: 'none'}}
            />
          }
          heading="utone-tuner"
          subheading="PA Auto Tuning"
        />
      }
      endContent={
        <HStack gap={4} vAlign="center">
          <Status {...apiStatus} />
          <Button
            label={mode === 'dark' ? 'ライトモードにする' : 'ダークモードにする'}
            variant="ghost"
            isIconOnly
            icon={<Icon icon={mode === 'dark' ? SunIcon : MoonIcon} size="md" />}
            onClick={onToggleMode}
          />
        </HStack>
      }
    />
  );
}

function ControlCard({state, output, onOutput}: {state: State; output: string; onOutput: (o: string) => void}) {
  const run = state.run;
  const [positions, setPositions] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const active = isActive(run);

  async function call(path: string, body?: unknown) {
    setError(null);
    try {
      await post(path, body);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <Card>
      <VStack gap={4}>
        <Heading level={4} accessibilityLevel={2}>
          補正
        </Heading>
        <Selector
          label="出力"
          options={state.outputs.map(o => ({value: o.name, label: o.name, description: `${o.geq} · ${o.target}`}))}
          value={output}
          onChange={v => v && onOutput(v)}
          isDisabled={active}
          disabledMessage="tune の実行中は変えられません"
        />
        <NumberInput
          label="マイク位置の数"
          description="複数の位置で測って平均します"
          value={positions}
          onChange={setPositions}
          min={1}
          max={16}
          isIntegerOnly
          hasNumberSteppers
          isDisabled={active}
        />
        <HStack gap={2}>
          <Button
            label="開始"
            variant="primary"
            icon={<Icon icon={PlayIcon} size="sm" />}
            isDisabled={active || !state.api.connected}
            clickAction={() => call('/api/tune', {output, positions})}
          />
          <Button
            label="中止"
            variant="destructive"
            icon={<Icon icon={StopIcon} size="sm" />}
            isDisabled={!active}
            clickAction={() => call('/api/tune/stop')}
          />
        </HStack>
        {error && <Banner status="error" title={error} />}
      </VStack>
    </Card>
  );
}

function ProgressCard({run}: {run: Run}) {
  const status = STATUS[run.status];
  const result = run.status === 'done' ? (run.kept ? '新しい GEQ を残しました' : '元の GEQ に戻しました') : '-';
  return (
    <Card>
      <VStack gap={4}>
        <HStack hAlign="between" vAlign="center">
          <Heading level={4} accessibilityLevel={2}>
            進み具合
          </Heading>
          <Status {...status} />
        </HStack>
        <MetadataList>
          <MetadataListItem label="出力">{run.output ?? '-'}</MetadataListItem>
          <MetadataListItem label="手順">{stepText(run)}</MetadataListItem>
          <MetadataListItem label="テストレベル">{db(run.level_dbfs, 'dBFS')}</MetadataListItem>
          <MetadataListItem label="S/N">{db(run.snr_db)}</MetadataListItem>
          <MetadataListItem label="ずれ (補正前)">{db(run.before_rms_db, 'dB RMS')}</MetadataListItem>
          <MetadataListItem label="ずれ (補正後)">{db(run.after_rms_db, 'dB RMS')}</MetadataListItem>
          <MetadataListItem label="結果">{result}</MetadataListItem>
        </MetadataList>
        {run.status === 'error' && run.error && <Banner status="error" title="tune に失敗しました" description={run.error} />}
        {run.result_dir && (
          <Text type="supporting" color="secondary">
            保存先: {run.result_dir}
          </Text>
        )}
      </VStack>
    </Card>
  );
}

function MicDialog({run}: {run: Run}) {
  const prompt = run.prompt;
  return (
    <Dialog isOpen={prompt !== null} onOpenChange={() => undefined} purpose="required" width={440}>
      <VStack gap={4}>
        <DialogHeader
          title={prompt ? `マイクを位置 ${prompt.index + 1}/${prompt.total} に置いてください` : ''}
          subtitle="置いたら「続ける」で測定します"
          hasDivider={false}
        />
        <HStack gap={2} hAlign="end">
          <Button label="中止" variant="destructive" clickAction={() => post('/api/tune/stop')} />
          <Button label="続ける" variant="primary" clickAction={() => post('/api/tune/continue')} />
        </HStack>
      </VStack>
    </Dialog>
  );
}

function Charts({state, output}: {state: State; output: string}) {
  const run = state.run;
  const geqTarget = state.outputs.find(o => o.name === output)?.geq ?? '';
  const applied = isActive(run) && run.geq === geqTarget ? run.applied_gains_db : null;
  return (
    <VStack gap={4}>
      <Card>
        <VStack gap={4}>
          <HStack hAlign="between" vAlign="center">
            <Heading level={4} accessibilityLevel={2}>
              周波数特性
            </Heading>
            <Text type="supporting" color="secondary">
              dB (1/6 オクターブ平滑化)
            </Text>
          </HStack>
          <ResponseChart responses={state.responses} />
        </VStack>
      </Card>
      <Card>
        <VStack gap={4}>
          <HStack hAlign="between" vAlign="center">
            <Heading level={4} accessibilityLevel={2}>
              GEQ
            </Heading>
            <Text type="supporting" color="secondary">
              {output} ({geqTarget}) · dB
            </Text>
          </HStack>
          <GeqChart geq={state.geq[geqTarget]} bandsHz={state.bands_hz} gridHz={state.grid_hz} applied={applied} />
        </VStack>
      </Card>
    </VStack>
  );
}

export default function App({mode, onToggleMode}: {mode: Mode; onToggleMode: () => void}) {
  const {state, isConnected} = useLive();
  const [selected, setSelected] = useState<string | null>(null);
  const run = state?.run;
  // the output the last run tuned, until another one is chosen; always the running one while a run is active
  const chosen = selected ?? run?.output ?? state?.outputs[0]?.name ?? '';
  const output = run?.output && isActive(run) ? run.output : chosen;

  useEffect(() => {
    document.title = run && isActive(run) ? `${STATUS[run.status].label} - utone-tuner` : 'utone-tuner';
  }, [run]);

  return (
    <Layout
      height="fill"
      header={
        <LayoutHeader hasDivider>
          <Header state={state} isConnected={isConnected} mode={mode} onToggleMode={onToggleMode} />
        </LayoutHeader>
      }
      start={
        state && (
          <LayoutPanel width={380} padding={6} label="操作と進み具合">
            <VStack gap={4}>
              <ControlCard state={state} output={output} onOutput={setSelected} />
              <ProgressCard run={state.run} />
            </VStack>
          </LayoutPanel>
        )
      }
      content={
        <LayoutContent role="main" padding={6}>
          <VStack gap={4}>
            {!isConnected && (
              <Banner status="error" title="GUI サーバーとの接続が切れました。つなぎ直しています…" />
            )}
            {isConnected && state && !state.api.connected && (
              <Banner
                status="warning"
                title="soundcraft-api に接続できません"
                description={state.api.error ?? undefined}
              />
            )}
            {state && <Charts state={state} output={output} />}
            {state && <MicDialog run={state.run} />}
          </VStack>
        </LayoutContent>
      }
    />
  );
}
