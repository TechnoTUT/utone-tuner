import {Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis} from 'recharts';
import {VStack} from '@astryxdesign/core/Layout';
import type {Geq} from './live';
import {chrome, colors, EmptyChart, FREQ_TICKS, formatHz, Legend, TooltipCard} from './chart';
import type {LegendEntry} from './chart';

const GAIN_TICKS = [-15, -12, -9, -6, -3, 0, 3, 6, 9, 12, 15];
// bar width in chart pixels; the band spacing (1/3 octave) is about twice this on a typical card
const BAR_WIDTH = 10;

interface BarShapeProps {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  fill?: string;
}

/** The gain the run wrote: a short level mark across the band, so the live bar can be seen rising to it. */
function AppliedMark({cx, cy, stroke}: {cx?: number; cy?: number; stroke?: string}) {
  if (cx === undefined || cy === undefined || Number.isNaN(cy)) {
    return <g />;
  }
  return <line x1={cx - BAR_WIDTH} x2={cx + BAR_WIDTH} y1={cy} y2={cy} stroke={stroke} strokeWidth={2.5} strokeLinecap="round" />;
}

/** Recharts sizes bars on a numeric axis by the closest pair of data points (the curve), so draw them here. */
function GainBar({x = 0, y = 0, width = 0, height = 0, fill}: BarShapeProps) {
  const top = height < 0 ? y + height : y;
  return <rect x={x + width / 2 - BAR_WIDTH / 2} y={top} width={BAR_WIDTH} height={Math.abs(height)} rx={2} fill={fill} />;
}

interface Row {
  f: number;
  band?: number;
  gain?: number;
  applied?: number;
  curve?: number;
}

function rowsOf(geq: Geq, bandsHz: number[], gridHz: number[], applied: number[] | null): Row[] {
  const rows: Row[] = gridHz.map((f, i) => ({f, curve: geq.curve_db[i]}));
  bandsHz.forEach((f, i) => {
    rows.push({f, band: i + 1, gain: geq.gains_db[i], applied: applied?.[i]});
  });
  return rows.sort((a, b) => a.f - b.f);
}

export function GeqChart({
  geq,
  bandsHz,
  gridHz,
  applied,
}: {
  geq: Geq | undefined;
  bandsHz: number[];
  gridHz: number[];
  applied: number[] | null;
}) {
  if (!geq) {
    return <EmptyChart>ミキサーの GEQ を読み込んでいます</EmptyChart>;
  }
  const rows = rowsOf(geq, bandsHz, gridHz, applied);
  const barColor = geq.bypass ? colors.neutral : colors.series[0];
  const legend: LegendEntry[] = [
    {label: geq.bypass ? 'ミキサーの値 (バイパス中)' : 'ミキサーの値', color: barColor, mark: 'bar'},
    {label: '合成カーブ (GEQ モデル)', color: colors.series[1], mark: 'solid'},
  ];
  if (applied) {
    legend.push({label: 'tune が書き込んだ値 (ブーストはゆっくり上がる)', color: colors.neutral, mark: 'solid'});
  }

  return (
    <VStack gap={3}>
      <ResponsiveContainer width="100%" height={300}>
        <ComposedChart data={rows} margin={{top: 8, right: 16, left: 0, bottom: 4}}>
          <CartesianGrid stroke={chrome.grid} vertical={false} />
          <XAxis
            dataKey="f"
            type="number"
            scale="log"
            domain={[18, 22000]}
            ticks={FREQ_TICKS}
            tickFormatter={formatHz}
            tick={chrome.tick}
            axisLine={false}
            tickLine={false}
            allowDataOverflow
          />
          <YAxis
            domain={[-15, 15]}
            ticks={GAIN_TICKS}
            tick={chrome.tick}
            axisLine={false}
            tickLine={false}
            width={44}
          />
          <ReferenceLine y={0} stroke={colors.neutral} />
          <Tooltip
            cursor={{stroke: chrome.grid}}
            isAnimationActive={false}
            content={({active, payload}) => {
              const row = payload?.[0]?.payload as Row | undefined;
              if (!active || !row) {
                return null;
              }
              if (row.band === undefined) {
                return (
                  <TooltipCard
                    title={`${formatHz(row.f)} Hz`}
                    rows={[{label: '合成カーブ', value: `${row.curve?.toFixed(1)} dB`, color: colors.series[1]}]}
                  />
                );
              }
              const items = [{label: 'ミキサー', value: `${row.gain?.toFixed(1)} dB`, color: barColor}];
              if (row.applied !== undefined) {
                items.push({label: 'tune', value: `${row.applied.toFixed(1)} dB`, color: colors.neutral});
              }
              return <TooltipCard title={`バンド ${row.band} (${formatHz(row.f)} Hz)`} rows={items} />;
            }}
          />
          <Bar dataKey="gain" name="ミキサー" fill={barColor} shape={GainBar} isAnimationActive={false} />
          <Line
            dataKey="curve"
            name="合成カーブ"
            type="monotone"
            stroke={colors.series[1]}
            strokeWidth={2}
            dot={false}
            activeDot={false}
            connectNulls
            isAnimationActive={false}
          />
          {applied && (
            <Line
              dataKey="applied"
              name="tune"
              stroke="none"
              dot={props => <AppliedMark key={`${props.cx}`} cx={props.cx} cy={props.cy} stroke={colors.neutral} />}
              activeDot={false}
              isAnimationActive={false}
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
      <Legend entries={legend} />
    </VStack>
  );
}
