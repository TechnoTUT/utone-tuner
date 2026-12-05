import {CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis} from 'recharts';
import {VStack} from '@astryxdesign/core/Layout';
import type {Curve, Responses} from './live';
import {chrome, colors, EmptyChart, FREQ_TICKS, formatHz, Legend, TooltipCard} from './chart';
import type {LegendEntry} from './chart';

interface Series {
  key: string;
  label: string;
  curve: Curve;
  color: string;
  isDashed?: boolean;
  isFaint?: boolean;
}

function seriesOf(r: Responses): Series[] {
  const out: Series[] = [];
  if (r.target) {
    out.push({key: 'target', label: '目標', curve: r.target, color: colors.neutral, isDashed: true});
  }
  if (r.noise) {
    out.push({key: 'noise', label: '暗騒音', curve: r.noise, color: colors.neutral, isFaint: true});
  }
  if (r.before) {
    out.push({key: 'before', label: '補正前', curve: r.before, color: colors.series[0]});
  }
  const last = r.iterations.at(-1);
  for (const it of r.iterations) {
    const color = colors.series[Math.min(it.iteration, colors.series.length - 1)];
    if (it.measured) {
      out.push({key: `measured${it.iteration}`, label: `補正 ${it.iteration} 回目`, curve: it.measured, color});
    }
    // only the latest prediction: earlier ones are superseded by their measurement
    if (it === last && it.predicted && !it.measured) {
      out.push({
        key: `predicted${it.iteration}`,
        label: `補正 ${it.iteration} 回目の予測`,
        curve: it.predicted,
        color,
        isDashed: true,
      });
    }
  }
  return out;
}

type Row = Record<string, number>;

function rowsOf(series: Series[]): Row[] {
  const rows = new Map<number, Row>();
  for (const s of series) {
    s.curve.freqs.forEach((f, i) => {
      const row = rows.get(f) ?? {f};
      row[s.key] = s.curve.db[i];
      rows.set(f, row);
    });
  }
  return [...rows.values()].sort((a, b) => a.f - b.f);
}

/** Level axis: 30 dB below to 15 dB above the target's flat part, like the saved plot.png. */
function domainOf(r: Responses): [number, number] | ['auto', 'auto'] {
  if (!r.target) {
    return ['auto', 'auto'];
  }
  const top = Math.ceil(Math.max(...r.target.db) / 5) * 5;
  return [top - 30, top + 15];
}

export function ResponseChart({responses}: {responses: Responses}) {
  const series = seriesOf(responses);
  if (series.length === 0) {
    return <EmptyChart>tune を開始すると、測定した特性がここに表示されます</EmptyChart>;
  }
  const rows = rowsOf(series);
  const legend: LegendEntry[] = series.map(s => ({
    label: s.label,
    color: s.color,
    mark: s.isDashed ? 'dashed' : 'solid',
  }));

  return (
    <VStack gap={3}>
      <ResponsiveContainer width="100%" height={360}>
        <LineChart data={rows} margin={{top: 8, right: 16, left: 0, bottom: 4}}>
          <CartesianGrid stroke={chrome.grid} />
          <XAxis
            dataKey="f"
            type="number"
            scale="log"
            domain={[20, 20000]}
            ticks={FREQ_TICKS}
            tickFormatter={formatHz}
            tick={chrome.tick}
            axisLine={false}
            tickLine={false}
            allowDataOverflow
          />
          <YAxis
            domain={domainOf(responses)}
            tick={chrome.tick}
            tickFormatter={(v: number) => `${Math.round(v)}`}
            axisLine={false}
            tickLine={false}
            width={44}
            allowDataOverflow
          />
          <Tooltip
            cursor={{stroke: chrome.grid}}
            isAnimationActive={false}
            content={({active, payload, label}) =>
              active && payload?.length ? (
                <TooltipCard
                  title={`${formatHz(Number(label))} Hz`}
                  rows={payload.map(p => ({
                    label: String(p.name),
                    value: `${Number(p.value).toFixed(1)} dB`,
                    color: String(p.color),
                  }))}
                />
              ) : null
            }
          />
          {series.map(s => (
            <Line
              key={s.key}
              dataKey={s.key}
              name={s.label}
              type="monotone"
              stroke={s.color}
              strokeWidth={s.isFaint ? 1 : 2}
              strokeOpacity={s.isFaint ? 0.6 : 1}
              strokeDasharray={s.isDashed ? '6 4' : undefined}
              dot={false}
              activeDot={{r: 4}}
              connectNulls
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <Legend entries={legend} />
    </VStack>
  );
}
