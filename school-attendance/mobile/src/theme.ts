// Matches the parent and admin web portal: ink, paper, ruled lines and a green tick.
export const colors = {
  paper: '#F7F9FC',
  sheet: '#FFFFFF',
  ink: '#17233A',
  inkSoft: '#4A5870',
  rule: '#C9D6E8',
  ruleStrong: '#8FA3C2',
  tick: '#17794A',
  tickWash: '#E8F4ED',
  amber: '#A85D00',
  amberWash: '#FBF1E1',
  stamp: '#A5271E',
  stampWash: '#FBEBE9',
  link: '#1D3FA6',
};

export const type = {
  title: { fontSize: 26, lineHeight: 32, fontWeight: '700' as const, color: colors.ink },
  heading: { fontSize: 18, lineHeight: 24, fontWeight: '700' as const, color: colors.ink },
  body: { fontSize: 16, lineHeight: 24, color: colors.ink },
  small: { fontSize: 14, lineHeight: 20, color: colors.inkSoft },
};

export const TOUCH = 48; // minimum height of anything you tap
