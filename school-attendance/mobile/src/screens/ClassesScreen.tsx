import { useState } from 'react';
import { Alert, FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { SyncBanner } from '../components/SyncBanner';
import { Button, TextLink } from '../components/ui';
import { useApp } from '../state';
import { colors, TOUCH, type } from '../theme';

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

export function ClassesScreen({
  onOpenClass, onOpenAttention,
}: { onOpenClass: (id: number) => void; onOpenAttention: () => void }) {
  const app = useApp();
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    setRefreshing(true);
    await app.refreshClasses();
    setRefreshing(false);
  }

  function confirmSignOut() {
    const waiting = app.sync.pending;
    if (waiting === 0) return void app.signOut();
    Alert.alert(
      'Sign out?',
      `${waiting} ${waiting === 1 ? 'tick has' : 'ticks have'} not reached the school yet. They stay safe on this phone and are sent the next time you sign in as ${app.session?.email}.`,
      [
        { text: 'Stay signed in', style: 'cancel' },
        { text: 'Sign out', style: 'destructive', onPress: () => void app.signOut() },
      ],
    );
  }

  return (
    <View style={styles.page}>
      <View style={styles.header}>
        <View style={{ flex: 1 }}>
          <Text style={type.title} accessibilityRole="header">Your classes</Text>
          <Text style={type.small}>{app.session?.fullName}</Text>
        </View>
        <TextLink label="Sign out" onPress={confirmSignOut} />
      </View>

      <SyncBanner onSignIn={() => void app.signOut()} />

      {app.sync.rejected > 0 ? (
        <Pressable accessibilityRole="button" onPress={onOpenAttention} style={styles.attention}>
          <Text style={[type.body, { fontWeight: '700', color: colors.stamp }]}>
            {app.sync.rejected} {app.sync.rejected === 1 ? 'tick was' : 'ticks were'} not accepted. Tap to see why.
          </Text>
        </Pressable>
      ) : null}

      <FlatList
        data={app.classes}
        keyExtractor={(c) => String(c.id)}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => void refresh()} />}
        contentContainerStyle={{ paddingBottom: 24 }}
        ListEmptyComponent={
          <View style={styles.empty}>
            <Text style={type.body}>
              {app.classesFetchedAt
                ? 'No classes are assigned to you yet. Ask the school office to add you to a class.'
                : 'Your classes have not loaded yet. Connect to the internet once so the app can download your class lists. After that it works without a connection.'}
            </Text>
            <Button label="Try again" variant="quiet" onPress={() => void refresh()} />
          </View>
        }
        ListFooterComponent={
          app.classesFetchedAt ? (
            <Text style={[type.small, styles.footer]}>
              Class lists last updated at {clock(app.classesFetchedAt)}. Pull down to update.
            </Text>
          ) : undefined
        }
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${item.name}, ${item.students.length} students`}
            onPress={() => onOpenClass(item.id)}
            style={({ pressed }) => [styles.row, pressed && { backgroundColor: '#E9EEF6' }]}
          >
            <Text style={styles.className}>{item.name}</Text>
            <Text style={type.small}>{item.students.length} {item.students.length === 1 ? 'student' : 'students'}</Text>
          </Pressable>
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.paper },
  header: { flexDirection: 'row', alignItems: 'center', padding: 16, gap: 12 },
  row: {
    minHeight: TOUCH + 16, paddingHorizontal: 16, paddingVertical: 12, justifyContent: 'center',
    borderBottomWidth: 1, borderBottomColor: colors.rule, backgroundColor: colors.sheet,
  },
  className: { fontSize: 20, lineHeight: 28, fontWeight: '700', color: colors.ink },
  empty: { padding: 16, gap: 12 },
  footer: { padding: 16 },
  attention: { padding: 12, backgroundColor: colors.stampWash, borderLeftWidth: 4, borderLeftColor: colors.stamp },
});
