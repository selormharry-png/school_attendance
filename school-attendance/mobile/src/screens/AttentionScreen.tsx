import { useCallback, useEffect, useState } from 'react';
import { FlatList, StyleSheet, Text, View } from 'react-native';
import { Button, TextLink } from '../components/ui';
import { useApp } from '../state';
import type { RejectedRecord } from '../sync/types';
import { colors, type } from '../theme';

const when = (iso: string) => new Date(iso).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

/** Ticks the school refused. They are kept here so none disappears without the teacher knowing. */
export function AttentionScreen({ onBack }: { onBack: () => void }) {
  const { queue, classes, syncNow, sync } = useApp();
  const [items, setItems] = useState<RejectedRecord[]>([]);

  const load = useCallback(async () => {
    if (queue) setItems(await queue.rejected());
  }, [queue]);
  useEffect(() => { void load(); }, [load, sync.rejected]);

  const students = new Map(classes.flatMap((c) => c.students.map((s) => [s.id, { name: s.full_name, cls: c.name }] as const)));

  async function dismiss(id: string) {
    await queue?.dismissRejected(id);
    await load();
    await syncNow(); // refreshes the counts shown elsewhere
  }

  return (
    <View style={styles.page}>
      <View style={styles.header}>
        <TextLink label="Back" onPress={onBack} />
        <Text style={type.heading} accessibilityRole="header">Ticks not accepted</Text>
      </View>
      <Text style={[type.body, styles.intro]}>
        The school could not accept these ticks. Fix the problem if you can (for example, ask the office to check which classes you take), then tick the student again.
      </Text>
      <FlatList
        data={items}
        keyExtractor={(i) => i.record.client_id}
        ListEmptyComponent={<Text style={[type.body, { padding: 16 }]}>Nothing to check. Every tick was accepted.</Text>}
        renderItem={({ item }) => {
          const s = students.get(item.record.student_id);
          return (
            <View style={styles.row}>
              <Text style={styles.name}>{s ? s.name : `Student ${item.record.student_id}`}</Text>
              <Text style={type.small}>
                {item.record.kind === 'in' ? 'Arrival' : 'Departure'} at {when(item.record.occurred_at)}{s ? `, ${s.cls}` : ''}
              </Text>
              <Text style={[type.body, { color: colors.stamp }]}>{item.reason}</Text>
              <View style={{ alignSelf: 'flex-start', marginTop: 8 }}>
                <Button label="Dismiss" variant="quiet" onPress={() => void dismiss(item.record.client_id)} />
              </View>
            </View>
          );
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.paper },
  header: { flexDirection: 'row', alignItems: 'center', gap: 16, padding: 16 },
  intro: { paddingHorizontal: 16, paddingBottom: 8 },
  row: { padding: 16, gap: 2, backgroundColor: colors.sheet, borderBottomWidth: 1, borderBottomColor: colors.rule },
  name: { fontSize: 18, lineHeight: 24, fontWeight: '700', color: colors.ink },
});
