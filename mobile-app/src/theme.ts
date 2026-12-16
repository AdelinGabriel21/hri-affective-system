export const colors = {
  background: '#F3F6F7',
  card: '#FFFFFF',
  border: '#DCE4E7',
  text: '#13262D',
  muted: '#566A72',
  primary: '#0B6B7A',
  onPrimary: '#FFFFFF',
  danger: '#B3372B',
  good: '#1D7A4C',
  goodSoft: '#E0F2E8',
  warning: '#8A5A00',
  warningSoft: '#FCF0D6',
  bad: '#B3372B',
  badSoft: '#FBE6E3',
  neutralSoft: '#E8EEF0',
} as const;

export type Tone = 'good' | 'warning' | 'bad' | 'neutral';

export const tones: Record<Tone, { text: string; background: string }> = {
  good: { text: colors.good, background: colors.goodSoft },
  warning: { text: colors.warning, background: colors.warningSoft },
  bad: { text: colors.bad, background: colors.badSoft },
  neutral: { text: colors.muted, background: colors.neutralSoft },
};
