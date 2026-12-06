using System.Collections.Generic;
using System.Linq;

namespace Mystery.Core
{
    // Bu dosyadaki sınıflar oyunun İÇERİĞİNİ tanımlar (eşyalar, tıklanabilir alanlar, diyaloglar...).
    // Kod değil veri gibi düşün: yeni bir oda yapmak için yeni bir RoomDefinition yazman yeterli.

    public enum EffectType
    {
        Message,        // Ekranda bir mesaj göster
        GiveItem,       // Envantere eşya ekle
        RemoveItem,     // Envanterden eşya çıkar
        SetFlag,        // Bir olayın gerçekleştiğini işaretle
        ClearFlag,
        StartDialogue,  // Diyalog penceresini aç
        OpenCodeLock,   // Şifreli kilit penceresini aç
        Win             // Bölüm bitti
    }

    public sealed class Effect
    {
        public EffectType Type { get; }
        public string Value { get; }

        private Effect(EffectType type, string value)
        {
            Type = type;
            Value = value;
        }

        public static Effect Message(string text) => new Effect(EffectType.Message, text);
        public static Effect Give(string itemId) => new Effect(EffectType.GiveItem, itemId);
        public static Effect Take(string itemId) => new Effect(EffectType.RemoveItem, itemId);
        public static Effect Set(string flag) => new Effect(EffectType.SetFlag, flag);
        public static Effect Clear(string flag) => new Effect(EffectType.ClearFlag, flag);
        public static Effect Dialogue(string dialogueId) => new Effect(EffectType.StartDialogue, dialogueId);
        public static Effect CodeLock(string lockId) => new Effect(EffectType.OpenCodeLock, lockId);
        public static Effect Win() => new Effect(EffectType.Win, null);
    }

    /// <summary>Bayrak koşulları: hepsi Require'da olmalı, hiçbiri Forbid'de olmamalı.</summary>
    public sealed class Condition
    {
        public static readonly Condition Always = new Condition();

        public string[] Require { get; set; } = new string[0];
        public string[] Forbid { get; set; } = new string[0];

        public bool IsMet(GameState state) =>
            Require.All(state.HasFlag) && !Forbid.Any(state.HasFlag);

        public static Condition If(params string[] flags) => new Condition { Require = flags };
        public static Condition IfNot(params string[] flags) => new Condition { Forbid = flags };
    }

    public sealed class ItemDef
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public string Description { get; set; }
    }

    /// <summary>
    /// Bir alana tıklandığında (ya da üzerinde eşya kullanıldığında) ne olacağını anlatan kural.
    /// UsingItem null ise "eşyasız tıklama" demektir.
    /// </summary>
    public sealed class InteractionRule
    {
        public string UsingItem { get; set; }
        public Condition When { get; set; } = Condition.Always;
        public List<Effect> Effects { get; set; } = new List<Effect>();
    }

    public sealed class Hotspot
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public List<InteractionRule> Rules { get; set; } = new List<InteractionRule>();

        /// <summary>Hiçbir kurala uymayan bir eşya kullanıldığında gösterilen mesaj.</summary>
        public string WrongItemMessage { get; set; } = "Bunun burada bir işe yarayacağını sanmıyorum.";
    }

    public sealed class Combination
    {
        public string ItemA { get; set; }
        public string ItemB { get; set; }
        public string Result { get; set; }
        public string Message { get; set; }

        public bool Matches(string a, string b) =>
            (a == ItemA && b == ItemB) || (a == ItemB && b == ItemA);
    }

    public sealed class DialogueChoice
    {
        public string Text { get; set; }
        /// <summary>Gidilecek düğüm. null ise diyalog biter.</summary>
        public string Next { get; set; }
        public Condition When { get; set; } = Condition.Always;
        public List<Effect> Effects { get; set; } = new List<Effect>();
    }

    public sealed class DialogueNode
    {
        public string Id { get; set; }
        public string Speaker { get; set; }
        public string Text { get; set; }
        public List<DialogueChoice> Choices { get; set; } = new List<DialogueChoice>();
    }

    /// <summary>Koşula göre hangi düğümden başlanacağı (ör. ilk tanışma vs. sonraki konuşmalar).</summary>
    public sealed class DialogueEntry
    {
        public Condition When { get; set; } = Condition.Always;
        public string NodeId { get; set; }
    }

    public sealed class Dialogue
    {
        public string Id { get; set; }
        public List<DialogueEntry> Entries { get; set; } = new List<DialogueEntry>();
        public List<DialogueNode> Nodes { get; set; } = new List<DialogueNode>();

        public DialogueNode Node(string id) => Nodes.FirstOrDefault(n => n.Id == id);
    }

    public sealed class CodeLockDef
    {
        public string Id { get; set; }
        public string Title { get; set; }
        public string Code { get; set; }

        /// <summary>
        /// Oyuncunun şifreyi bulabilmesi için gereken ipucu bayrakları.
        /// Oyun bunları zorunlu tutmaz; testler bunlara ulaşılabildiğini doğrular.
        /// </summary>
        public string[] ClueFlags { get; set; } = new string[0];

        public List<Effect> OnSuccess { get; set; } = new List<Effect>();
        public string WrongCodeMessage { get; set; } = "Yanlış şifre.";
    }

    public sealed class RoomDefinition
    {
        public string Id { get; set; }
        public string Title { get; set; }
        public string IntroText { get; set; }
        public List<ItemDef> Items { get; set; } = new List<ItemDef>();
        public List<Hotspot> Hotspots { get; set; } = new List<Hotspot>();
        public List<Combination> Combinations { get; set; } = new List<Combination>();
        public List<Dialogue> Dialogues { get; set; } = new List<Dialogue>();
        public List<CodeLockDef> CodeLocks { get; set; } = new List<CodeLockDef>();

        public ItemDef Item(string id) => Items.FirstOrDefault(i => i.Id == id);
        public Hotspot Hotspot(string id) => Hotspots.FirstOrDefault(h => h.Id == id);
        public Dialogue Dialogue(string id) => Dialogues.FirstOrDefault(d => d.Id == id);
        public CodeLockDef CodeLock(string id) => CodeLocks.FirstOrDefault(c => c.Id == id);
    }
}
