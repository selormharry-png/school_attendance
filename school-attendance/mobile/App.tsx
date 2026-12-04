import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { ActivityIndicator, BackHandler, Image, StyleSheet, View } from 'react-native';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { AttentionScreen } from './src/screens/AttentionScreen';
import { ClassesScreen } from './src/screens/ClassesScreen';
import { LoginScreen } from './src/screens/LoginScreen';
import { PasswordScreen } from './src/screens/PasswordScreen';
import { RosterScreen } from './src/screens/RosterScreen';
import { AppProvider, useApp } from './src/state';
import { colors } from './src/theme';

type Page = { name: 'classes' } | { name: 'roster'; classId: number } | { name: 'attention' };

function Shell() {
  const { ready, session } = useApp();
  const insets = useSafeAreaInsets();
  const [page, setPage] = useState<Page>({ name: 'classes' });

  // The Android back button goes up one level instead of closing the app.
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (page.name === 'classes') return false;
      setPage({ name: 'classes' });
      return true;
    });
    return () => sub.remove();
  }, [page.name]);

  // A different person signing in starts from the class list.
  useEffect(() => { if (!session) setPage({ name: 'classes' }); }, [session]);

  let body;
  if (!ready) body = <ActivityIndicator style={{ flex: 1 }} color={colors.ink} />;
  else if (!session) body = <LoginScreen />;
  else if (session.mustChangePassword) body = <PasswordScreen />;
  else if (page.name === 'roster') body = <RosterScreen classId={page.classId} onBack={() => setPage({ name: 'classes' })} />;
  else if (page.name === 'attention') body = <AttentionScreen onBack={() => setPage({ name: 'classes' })} />;
  else body = <ClassesScreen onOpenClass={(classId) => setPage({ name: 'roster', classId })} onOpenAttention={() => setPage({ name: 'attention' })} />;

  return (
    <View style={{ flex: 1, backgroundColor: colors.paper, paddingTop: insets.top, paddingBottom: insets.bottom }}>
      {body}
      {/* The school seal, large in the middle of every screen. It sits above the screen
          (so lists and cards do not hide it), ignores touches, and is see-through. */}
      <View style={[StyleSheet.absoluteFill, styles.sealLayer]}>
        <Image source={require('./assets/brand/seal.png')} style={styles.seal} resizeMode="contain" />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sealLayer: { alignItems: 'center', justifyContent: 'center', pointerEvents: 'none' },
  seal: { width: '85%', maxWidth: 520, aspectRatio: 1, opacity: 0.16 },
});

export default function App() {
  return (
    <SafeAreaProvider>
      <AppProvider>
        <Shell />
        <StatusBar style="dark" />
      </AppProvider>
    </SafeAreaProvider>
  );
}
