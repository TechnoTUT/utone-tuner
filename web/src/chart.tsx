import type {ReactNode} from 'react';
import {Card} from '@astryxdesign/core/Card';
import {HStack, VStack} from '@astryxdesign/core/Layout';
import {Icon} from '@astryxdesign/core/Icon';
import {Text} from '@astryxdesign/core/Text';
import {dataVars} from '@astryxdesign/core/theme/dataTokens.stylex';
import {MinusIcon, StopIcon} from '@heroicons/react/24/solid';
import {EllipsisHorizontalIcon} from '@heroicons/react/24/outline';

// Series colors: categorical hues in fixed order (validated light and dark), neutral for references.
export const colors = {
  neutral: dataVars['--color-data-neutral'],
  series: [
    dataVars['--color-data-categorical-blue'],
    dataVars['--color-data-categorical-orange'],
    dataVars['--color-data-categorical-purple'],
    dataVars['--color-data-categorical-green'],
  ],
};

export const chrome = {
  grid: 'var(--color-border)',
  tick: {fontSize: 'var(--font-size-sm)', fill: 'var(--color-text-secondary)'},
};

export const FREQ_TICKS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];

export function formatHz(hz: number): string {
  if (hz >= 1000) {
    const k = hz / 1000;
    return `${Number.isInteger(k) ? k : k.toFixed(k < 10 ? 1 : 0)}k`;
  }
  return `${Math.round(hz)}`;
}

export type LegendMark = 'solid' | 'dashed' | 'bar';

export interface LegendEntry {
  label: string;
  color: string;
  mark: LegendMark;
}

const markIcons = {solid: MinusIcon, dashed: EllipsisHorizontalIcon, bar: StopIcon};

export function Legend({entries}: {entries: LegendEntry[]}) {
  return (
    <HStack gap={5} vAlign="center" wrap="wrap">
      {entries.map(e => (
        <HStack key={e.label} gap={2} vAlign="center">
          <Icon icon={markIcons[e.mark]} size="sm" style={{color: e.color}} />
          <Text type="supporting" color="secondary">
            {e.label}
          </Text>
        </HStack>
      ))}
    </HStack>
  );
}

export function TooltipCard({title, rows}: {title: string; rows: {label: string; value: string; color: string}[]}) {
  return (
    <Card padding={3} elevation="med">
      <VStack gap={1}>
        <Text type="supporting" color="secondary">
          {title}
        </Text>
        {rows.map(r => (
          <HStack key={r.label} gap={2} vAlign="center">
            <Icon icon={StopIcon} size="xsm" style={{color: r.color}} />
            <Text type="supporting">
              {r.label}: {r.value}
            </Text>
          </HStack>
        ))}
      </VStack>
    </Card>
  );
}

export function EmptyChart({children}: {children: ReactNode}) {
  return (
    <VStack hAlign="center" vAlign="center" height={320}>
      <Text type="body" color="secondary">
        {children}
      </Text>
    </VStack>
  );
}
