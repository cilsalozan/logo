using System.Collections.Generic;
using System.Linq;

namespace Mystery.Core
{
    /// <summary>Bir oyuncu eyleminin sonucu: arayüzün ne göstermesi gerektiği.</summary>
    public sealed class Outcome
    {
        public List<string> Messages { get; } = new List<string>();
        public string StartDialogueId { get; set; }
        public string OpenCodeLockId { get; set; }
        public bool Won { get; set; }

        /// <summary>Eylem oyunda bir şeyi değiştirdi mi (bayrak / eşya)?</summary>
        public bool StateChanged { get; set; }
    }

    /// <summary>
    /// Oyunun kural motoru. Arayüz sadece bu sınıfı çağırır, dönen Outcome'a göre ekranı günceller.
    /// </summary>
    public sealed class RoomSession
    {
        public RoomDefinition Room { get; }
        public GameState State { get; }

        public RoomSession(RoomDefinition room, GameState state = null)
        {
            Room = room;
            State = state ?? new GameState();
        }

        public bool IsWon => State.HasFlag(Flags.Won);

        /// <summary>Bir alana tıkla. usingItemId doluysa o eşyayı alanda kullan.</summary>
        public Outcome Interact(string hotspotId, string usingItemId = null)
        {
            var outcome = new Outcome();
            var hotspot = Room.Hotspot(hotspotId);
            if (hotspot == null) return outcome;

            if (usingItemId != null && !State.HasItem(usingItemId)) return outcome;

            var rule = hotspot.Rules.FirstOrDefault(r => r.UsingItem == usingItemId && r.When.IsMet(State));
            if (rule == null)
            {
                if (usingItemId != null) outcome.Messages.Add(hotspot.WrongItemMessage);
                return outcome;
            }

            Apply(rule.Effects, outcome);
            return outcome;
        }

        /// <summary>İki eşyayı birleştirmeyi dene.</summary>
        public Outcome Combine(string itemA, string itemB)
        {
            var outcome = new Outcome();
            if (itemA == itemB || !State.HasItem(itemA) || !State.HasItem(itemB)) return outcome;

            var combo = Room.Combinations.FirstOrDefault(c => c.Matches(itemA, itemB));
            if (combo == null)
            {
                outcome.Messages.Add("Bunlar birlikte bir işe yaramıyor.");
                return outcome;
            }

            var effects = new List<Effect>
            {
                Effect.Take(itemA),
                Effect.Take(itemB),
                Effect.Give(combo.Result),
            };
            if (!string.IsNullOrEmpty(combo.Message)) effects.Add(Effect.Message(combo.Message));
            Apply(effects, outcome);
            return outcome;
        }

        /// <summary>Şifreli kilide kod gir.</summary>
        public Outcome SubmitCode(string lockId, string code)
        {
            var outcome = new Outcome();
            var codeLock = Room.CodeLock(lockId);
            if (codeLock == null) return outcome;

            if (code == codeLock.Code) Apply(codeLock.OnSuccess, outcome);
            else outcome.Messages.Add(codeLock.WrongCodeMessage);
            return outcome;
        }

        public DialogueRunner StartDialogue(string dialogueId)
        {
            var dialogue = Room.Dialogue(dialogueId);
            return dialogue == null ? null : new DialogueRunner(this, dialogue);
        }

        public string ItemName(string itemId) => Room.Item(itemId)?.Name ?? itemId;

        internal void Apply(IEnumerable<Effect> effects, Outcome outcome)
        {
            foreach (var e in effects)
            {
                switch (e.Type)
                {
                    case EffectType.Message:
                        outcome.Messages.Add(e.Value);
                        break;
                    case EffectType.GiveItem:
                        if (!State.HasItem(e.Value))
                        {
                            State.AddItem(e.Value);
                            outcome.StateChanged = true;
                        }
                        break;
                    case EffectType.RemoveItem:
                        if (State.HasItem(e.Value))
                        {
                            State.RemoveItem(e.Value);
                            outcome.StateChanged = true;
                        }
                        break;
                    case EffectType.SetFlag:
                        if (!State.HasFlag(e.Value))
                        {
                            State.SetFlag(e.Value);
                            outcome.StateChanged = true;
                        }
                        break;
                    case EffectType.ClearFlag:
                        if (State.HasFlag(e.Value))
                        {
                            State.ClearFlag(e.Value);
                            outcome.StateChanged = true;
                        }
                        break;
                    case EffectType.StartDialogue:
                        outcome.StartDialogueId = e.Value;
                        break;
                    case EffectType.OpenCodeLock:
                        outcome.OpenCodeLockId = e.Value;
                        break;
                    case EffectType.Win:
                        outcome.Won = true;
                        if (!State.HasFlag(Flags.Won))
                        {
                            State.SetFlag(Flags.Won);
                            outcome.StateChanged = true;
                        }
                        break;
                }
            }
        }
    }

    /// <summary>Motorun kendi kullandığı bayraklar.</summary>
    public static class Flags
    {
        public const string Won = "__won";
    }

    /// <summary>Tek bir diyaloğu adım adım yürütür.</summary>
    public sealed class DialogueRunner
    {
        private readonly RoomSession _session;
        private readonly Dialogue _dialogue;

        public DialogueNode Current { get; private set; }
        public bool IsFinished => Current == null;

        internal DialogueRunner(RoomSession session, Dialogue dialogue)
        {
            _session = session;
            _dialogue = dialogue;
            var entry = dialogue.Entries.FirstOrDefault(e => e.When.IsMet(session.State));
            Current = entry == null ? null : dialogue.Node(entry.NodeId);
        }

        /// <summary>Şu an seçilebilir cevaplar (koşulu sağlanmayanlar gizlenir).</summary>
        public List<DialogueChoice> AvailableChoices =>
            Current == null
                ? new List<DialogueChoice>()
                : Current.Choices.Where(c => c.When.IsMet(_session.State)).ToList();

        /// <summary>Testlerin belirli bir düğümden başlayabilmesi için.</summary>
        internal void JumpTo(string nodeId) => Current = _dialogue.Node(nodeId);

        public Outcome Choose(int index)
        {
            var outcome = new Outcome();
            var choices = AvailableChoices;
            if (index < 0 || index >= choices.Count) return outcome;

            var choice = choices[index];
            _session.Apply(choice.Effects, outcome);
            Current = choice.Next == null ? null : _dialogue.Node(choice.Next);
            return outcome;
        }
    }
}
