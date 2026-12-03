import { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { SyncBanner } from '../components/SyncBanner';
import { TextLink } from '../components/ui';
import { useApp } from '../state';
import { store } from '../storage';
import { loadServerDay, saveServerDay } from '../sync/cache';
import { buildMarks, markKey, type Mark } from '../sync/marks';
import { localDayKey } from '../sync/queue';
import { ApiError, type PendingRecord, type RosterStudent, type ServerRecord, type TickKind } from '../sync/types';
import { colors, TOUCH, type } from '../theme';

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

export function RosterScreen({ classId, onBack }: { classId: number; onBack: () => void }) {
  const app = useApp();
  const { queue, userKey, api } = app;
  const cls = app.classes.find((c) => c.id === classId);

  const [mode, setMode] = useState<TickKind>('in');
  const [pending, setPending] = useState<PendingRecord[]>([]);
  const [serverRecords, setServerRecords] = useState<ServerRecord[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  const reloadPending = useCallback(async () => {
    if (queue) setPending(await queue.pending());
  }, [queue]);

  // Ticks the school already has (including from other phones). Falls back to what was saved last time.
  const loadServer = useCallback(async (fromNetwork: boolean) => {
    if (!userKey) return;
    setServerRecords(await loadServerDay(store, userKey, classId));
    if (!fromNetwork) return;
    try {
      const fresh = await api.classAttendance(classId);
      await saveServerDay(store, userKey, classId, fresh);
      setServerRecords(fresh);
    } catch (e) {
      if (e instanceof ApiError && e.kind === 'auth') app.noteExpired();
    }
  }, [api, app, classId, userKey]);

  useEffect(() => { void loadServer(true); }, [loadServer]);
  useEffect(() => { void reloadPending(); }, [reloadPending, app.sync.pending]);
  useEffect(() => { if (app.sync.lastSyncedAt) void loadServer(true); }, [app.sync.lastSyncedAt]); // eslint-disable-line react-hooks/exhaustive-deps

  const today = localDayKey(new Date());
  const marks = useMemo(() => buildMarks(pending, serverRecords, classId, today), [pending, serverRecords, classId, today]);

  if (!cls) {
    return (
      <View style={styles.page}>
        <View style={styles.header}><TextLink label="Back" onPress={onBack} /></View>
        <Text style={[type.body, { padding: 16 }]}>This class is no longer in your list.</Text>
      </View>
    );
  }

  const count = (kind: TickKind) => cls.students.filter((s) => marks.has(markKey(s.id, kind))).length;

  async function toggle(student: RosterStudent) {
    if (!queue) return;
    const mark = marks.get(markKey(student.id, mode));
    if (!mark) {
      await queue.enqueue({ student_id: student.id, class_id: classId, kind: mode });
    } else if (mark.status === 'queued' && mark.clientId) {
      const result = await queue.remove(mark.clientId);
      if (result === 'in_flight') {
        Alert.alert('Sending right now', 'This tick is being sent to the school. Try again in a moment.');
        return;
      }
    } else {
      Alert.alert(
        'Already saved',
        `${student.full_name}'s ${mode === 'in' ? 'arrival' : 'departure'} was saved at ${clock(mark.at)}. If it is a mistake, ask the school office to remove it.`,
      );
      return;
    }
    await reloadPending();
    await app.ticksChanged();
  }

  async function refresh() {
    setRefreshing(true);
    await Promise.all([loadServer(true), app.refreshClasses()]);
    setRefreshing(false);
  }

  return (
    <View style={styles.page}>
      <View style={styles.header}>
        <TextLink label="Back" onPress={onBack} />
        <View style={{ flex: 1 }}>
          <Text style={type.heading} accessibilityRole="header">{cls.name}</Text>
          <Text style={type.small}>
            {count('in')} of {cls.students.length} arrived, {count('out')} left
          </Text>
        </View>
      </View>

      <View style={styles.modes} accessibilityRole="tablist">
        {(['in', 'out'] as const).map((kind) => (
          <Pressable
            key={kind}
            accessibilityRole="tab"
            accessibilityState={{ selected: mode === kind }}
            onPress={() => setMode(kind)}
            style={[styles.mode, mode === kind && styles.modeOn]}
          >
            <Text style={[styles.modeText, mode === kind && { color: '#fff' }]}>{kind === 'in' ? 'Arrival' : 'Departure'}</Text>
          </Pressable>
        ))}
      </View>

      <SyncBanner onSignIn={() => void app.signOut()} />

      <FlatList
        data={cls.students}
        keyExtractor={(s) => String(s.id)}
        extraData={marks}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => void refresh()} />}
        contentContainerStyle={{ paddingBottom: 32 }}
        ListEmptyComponent={<Text style={[type.body, { padding: 16 }]}>There are no students in this class yet.</Text>}
        renderItem={({ item }) => (
          <StudentRow student={item} mark={marks.get(markKey(item.id, mode))} mode={mode} onPress={() => void toggle(item)} />
        )}
      />
    </View>
  );
}

function StudentRow({
  student, mark, mode, onPress,
}: { student: RosterStudent; mark: Mark | undefined; mode: TickKind; onPress: () => void }) {
  const noun = mode === 'in' ? 'arrived' : 'left';
  const status = mark
    ? `${mark.status === 'saved' ? 'Saved' : 'Waiting to send'} ${clock(mark.at)}`
    : null;
  return (
    <Pressable
      accessibilityRole="checkbox"
      accessibilityState={{ checked: !!mark }}
      accessibilityLabel={`${student.full_name}, ${noun}`}
      accessibilityHint={status ?? undefined}
      onPress={onPress}
      style={({ pressed }) => [styles.row, mark && styles.rowOn, pressed && { opacity: 0.8 }]}
    >
      <View style={[styles.box, mark && styles.boxOn]}>
        {mark ? <Text style={styles.boxTick}>✓</Text> : null}
      </View>
      <View style={{ flex: 1 }}>
        <Text style={styles.name}>{student.full_name}</Text>
        <Text style={type.small}>{student.admission_no}</Text>
      </View>
      {status ? (
        <Text style={[type.small, { color: mark?.status === 'saved' ? colors.tick : colors.amber, fontWeight: '700' }]}>{status}</Text>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.paper },
  header: { flexDirection: 'row', alignItems: 'center', gap: 16, padding: 16 },
  modes: { flexDirection: 'row', marginHorizontal: 16, marginBottom: 8, borderWidth: 2, borderColor: colors.ink, borderRadius: 4, overflow: 'hidden' },
  mode: { flex: 1, minHeight: TOUCH, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.sheet },
  modeOn: { backgroundColor: colors.ink },
  modeText: { fontSize: 16, fontWeight: '700', color: colors.ink },
  row: {
    minHeight: TOUCH + 12, flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 8,
    backgroundColor: colors.sheet, borderBottomWidth: 1, borderBottomColor: colors.rule,
  },
  rowOn: { backgroundColor: colors.tickWash },
  box: { width: 32, height: 32, borderRadius: 4, borderWidth: 2, borderColor: colors.ruleStrong, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.sheet },
  boxOn: { backgroundColor: colors.tick, borderColor: colors.tick },
  boxTick: { color: '#fff', fontSize: 20, fontWeight: '700', lineHeight: 24 },
  name: { fontSize: 18, lineHeight: 24, fontWeight: '600', color: colors.ink },
});
