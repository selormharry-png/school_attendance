import { StyleSheet, Text, View } from 'react-native';
import { useApp } from '../state';
import { colors, type } from '../theme';
import { Button } from './ui';

const plural = (n: number) => `${n} ${n === 1 ? 'tick' : 'ticks'}`;

/** Always says, in plain words, whether anything is waiting and what will happen to it. */
export function SyncBanner({ onSignIn }: { onSignIn: () => void }) {
  const { sync, signInExpired, syncNow } = useApp();
  const { pending, online, syncing, lastError } = sync;

  if (signInExpired) {
    return (
      <Banner tone="warn" title="Your sign-in has expired">
        {pending > 0
          ? `${plural(pending)} saved on this phone. Sign in again to send them.`
          : 'Sign in again to keep sending attendance.'}
        <Button label="Sign in again" onPress={onSignIn} />
      </Banner>
    );
  }
  if (pending > 0 && online === false) {
    return (
      <Banner tone="warn" title="No connection">
        {`${plural(pending)} saved on this phone. They will be sent automatically when the internet is back. Keep taking attendance.`}
      </Banner>
    );
  }
  if (pending > 0 && syncing) {
    return <Banner tone="info" title={`Sending ${plural(pending)}…`} />;
  }
  if (pending > 0) {
    return (
      <Banner tone="warn" title={`${plural(pending)} waiting to send`}>
        {lastError === 'server' ? 'The school server is busy. We will try again shortly.' : 'Sending shortly.'}
        <Button label="Send now" variant="quiet" onPress={() => void syncNow()} />
      </Banner>
    );
  }
  if (online === false) {
    return (
      <Banner tone="warn" title="No connection">
        You can keep taking attendance. It will be sent when the internet is back.
      </Banner>
    );
  }
  return <Banner tone="ok" title="All ticks sent to the school" />;
}

function Banner({
  tone, title, children,
}: { tone: 'ok' | 'warn' | 'info'; title: string; children?: React.ReactNode }) {
  const bar = tone === 'ok' ? colors.tick : tone === 'warn' ? colors.amber : colors.ruleStrong;
  const bg = tone === 'ok' ? colors.tickWash : tone === 'warn' ? colors.amberWash : colors.sheet;
  const kids = Array.isArray(children) ? children : [children];
  return (
    <View accessibilityLiveRegion="polite" style={[styles.banner, { borderLeftColor: bar, backgroundColor: bg }]}>
      <Text style={styles.title}>{title}</Text>
      {kids.map((child, i) =>
        typeof child === 'string' ? <Text key={i} style={type.small}>{child}</Text> : child ? <View key={i} style={styles.action}>{child}</View> : null,
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  banner: { borderLeftWidth: 4, paddingVertical: 8, paddingHorizontal: 12, gap: 2 },
  title: { ...type.body, fontWeight: '700' },
  action: { marginTop: 8, alignSelf: 'flex-start' },
});
