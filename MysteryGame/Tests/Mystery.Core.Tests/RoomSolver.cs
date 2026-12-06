using System.Collections.Generic;
using System.Linq;
using Mystery.Core;

namespace Mystery.Core.Tests
{
    /// <summary>
    /// Bir odadaki tüm olası oyuncu eylemlerini deneyerek ulaşılabilir tüm durumları çıkarır.
    /// Bununla "oda çözülebilir mi?" ve "oyuncu bir çıkmaza girebilir mi?" sorularını cevaplarız.
    /// </summary>
    public sealed class RoomSolver
    {
        private readonly RoomDefinition _room;

        public Dictionary<string, GameState> States { get; } = new Dictionary<string, GameState>();
        public Dictionary<string, HashSet<string>> Edges { get; } = new Dictionary<string, HashSet<string>>();
        public string StartKey { get; }

        public RoomSolver(RoomDefinition room, GameState start = null)
        {
            _room = room;
            start = start ?? new GameState();
            StartKey = start.Key();
            Explore(start);
        }

        public IEnumerable<GameState> WinningStates => States.Values.Where(s => s.HasFlag(Flags.Won));

        /// <summary>Kazanmaya artık ulaşamayan (kazanılmamış) durumlar.</summary>
        public List<GameState> DeadEnds()
        {
            var canWin = new HashSet<string>(States.Where(kv => kv.Value.HasFlag(Flags.Won)).Select(kv => kv.Key));
            bool changed = true;
            while (changed)
            {
                changed = false;
                foreach (var kv in Edges)
                {
                    if (canWin.Contains(kv.Key)) continue;
                    if (kv.Value.Any(canWin.Contains))
                    {
                        canWin.Add(kv.Key);
                        changed = true;
                    }
                }
            }
            return States.Where(kv => !canWin.Contains(kv.Key)).Select(kv => kv.Value).ToList();
        }

        /// <summary>Başlangıçtan kazanmaya en kısa eylem sayısı (BFS).</summary>
        public int ShortestWinLength()
        {
            var dist = new Dictionary<string, int> { [StartKey] = 0 };
            var queue = new Queue<string>();
            queue.Enqueue(StartKey);
            while (queue.Count > 0)
            {
                var key = queue.Dequeue();
                if (States[key].HasFlag(Flags.Won)) return dist[key];
                foreach (var next in Edges[key])
                {
                    if (dist.ContainsKey(next)) continue;
                    dist[next] = dist[key] + 1;
                    queue.Enqueue(next);
                }
            }
            return -1;
        }

        private void Explore(GameState start)
        {
            var queue = new Queue<GameState>();
            Add(start, queue);

            while (queue.Count > 0)
            {
                var state = queue.Dequeue();
                var key = state.Key();
                if (state.HasFlag(Flags.Won)) continue;

                foreach (var next in Successors(state))
                {
                    Edges[key].Add(next.Key());
                    Add(next, queue);
                }
            }
        }

        private void Add(GameState state, Queue<GameState> queue)
        {
            var key = state.Key();
            if (States.ContainsKey(key)) return;
            States[key] = state;
            Edges[key] = new HashSet<string>();
            queue.Enqueue(state);
        }

        private IEnumerable<GameState> Successors(GameState state)
        {
            // 1) Her alana eşyasız ve envanterdeki her eşyayla tıkla
            foreach (var hotspot in _room.Hotspots)
            {
                var uses = new List<string> { null };
                uses.AddRange(state.Inventory);
                foreach (var item in uses)
                {
                    var copy = state.Clone();
                    var session = new RoomSession(_room, copy);
                    var outcome = session.Interact(hotspot.Id, item);
                    yield return copy;

                    if (outcome.StartDialogueId != null)
                        foreach (var s in ExploreDialogue(copy, outcome.StartDialogueId))
                            yield return s;

                    if (outcome.OpenCodeLockId != null)
                    {
                        var codeLock = _room.CodeLock(outcome.OpenCodeLockId);
                        // Oyuncu şifreyi ancak tüm ipuçlarını gördüyse "bilebilir".
                        if (codeLock.ClueFlags.All(copy.HasFlag))
                        {
                            var solved = copy.Clone();
                            new RoomSession(_room, solved).SubmitCode(codeLock.Id, codeLock.Code);
                            yield return solved;
                        }
                    }
                }
            }

            // 2) Her eşya çiftini birleştir
            var inv = state.Inventory.ToList();
            for (int i = 0; i < inv.Count; i++)
            for (int j = i + 1; j < inv.Count; j++)
            {
                var copy = state.Clone();
                new RoomSession(_room, copy).Combine(inv[i], inv[j]);
                yield return copy;
            }
        }

        /// <summary>Diyalogdaki tüm seçim yollarını dener; geçilen her durumu döndürür.</summary>
        private IEnumerable<GameState> ExploreDialogue(GameState state, string dialogueId)
        {
            var results = new List<GameState>();
            var visited = new HashSet<string>();
            var stack = new Stack<(GameState state, string nodeId)>();

            var first = new RoomSession(_room, state.Clone()).StartDialogue(dialogueId);
            if (first?.Current == null) return results;
            stack.Push((state, first.Current.Id));

            while (stack.Count > 0)
            {
                var (s, nodeId) = stack.Pop();
                if (!visited.Add(s.Key() + "@" + nodeId)) continue;

                int choiceCount = ChoicesAt(s, dialogueId, nodeId).Count;
                for (int i = 0; i < choiceCount; i++)
                {
                    var copy = s.Clone();
                    var runner = RunnerAt(copy, dialogueId, nodeId);
                    runner.Choose(i);
                    results.Add(copy);
                    if (!runner.IsFinished) stack.Push((copy, runner.Current.Id));
                }
            }
            return results;
        }

        private List<DialogueChoice> ChoicesAt(GameState s, string dialogueId, string nodeId) =>
            RunnerAt(s.Clone(), dialogueId, nodeId).AvailableChoices;

        private DialogueRunner RunnerAt(GameState s, string dialogueId, string nodeId)
        {
            var runner = new RoomSession(_room, s).StartDialogue(dialogueId);
            runner.JumpTo(nodeId);
            return runner;
        }
    }
}
