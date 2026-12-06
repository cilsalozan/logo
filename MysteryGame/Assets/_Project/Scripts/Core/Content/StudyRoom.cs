using System.Collections.Generic;

namespace Mystery.Core.Content
{
    /// <summary>
    /// Bölüm 1: Dedenin çalışma odası.
    ///
    /// Çözüm yolu:
    ///   1. Saksı          -> Küçük Anahtar
    ///   2. Çekmece + Küçük Anahtar -> Pilsiz El Feneri
    ///   3. Kitaplık       -> Pil
    ///   4. Pilsiz El Feneri + Pil  -> El Feneri
    ///   5. Karanlık Köşe + El Feneri -> Yırtık Not ("4 _ _ 7")
    ///   6. Pencere (Ayla) -> notu sor, saat ipucu
    ///   7. Duvar Saati    -> akrep 9, yelkovan 2
    ///   8. Kapı           -> 4927
    /// </summary>
    public static class StudyRoom
    {
        // Eşyalar
        public const string SmallKey = "small_key";
        public const string FlashlightEmpty = "flashlight_empty";
        public const string Battery = "battery";
        public const string Flashlight = "flashlight";
        public const string Note = "note";

        // Alanlar
        public const string Plant = "plant";
        public const string Drawer = "drawer";
        public const string Bookshelf = "bookshelf";
        public const string DarkCorner = "dark_corner";
        public const string Clock = "clock";
        public const string Window = "window";
        public const string Door = "door";

        // Bayraklar
        public const string GotKey = "got_key";
        public const string DrawerOpen = "drawer_open";
        public const string GotBattery = "got_battery";
        public const string GotNote = "got_note";
        public const string SawClock = "saw_clock";
        public const string MetAyla = "met_ayla";
        public const string AylaClockHint = "ayla_clock_hint";

        public const string AylaDialogue = "ayla";
        public const string DoorLock = "door_lock";
        public const string DoorCode = "4927";

        public static RoomDefinition Create()
        {
            return new RoomDefinition
            {
                Id = "study_room",
                Title = "Dedemin Çalışma Odası",
                IntroText = "Kapı arkamdan çarpıp kilitlendi! Dedemin eski çalışma odasında mahsur kaldım. Bir çıkış yolu bulmalıyım.",

                Items = new List<ItemDef>
                {
                    new ItemDef { Id = SmallKey, Name = "Küçük Anahtar", Description = "Paslı, minik bir anahtar. Bir çekmeceye uyabilir." },
                    new ItemDef { Id = FlashlightEmpty, Name = "Pilsiz Fener", Description = "Eski bir el feneri. Pil yuvası boş." },
                    new ItemDef { Id = Battery, Name = "Pil", Description = "Hâlâ dolu gibi görünen bir pil." },
                    new ItemDef { Id = Flashlight, Name = "El Feneri", Description = "Pırıl pırıl yanıyor." },
                    new ItemDef { Id = Note, Name = "Yırtık Not", Description = "Üzerinde \"4 _ _ 7\" yazıyor. Ortadaki iki rakam yırtılmış." },
                },

                Hotspots = new List<Hotspot>
                {
                    new Hotspot
                    {
                        Id = Plant, Name = "Saksı",
                        Rules =
                        {
                            Rule(Condition.IfNot(GotKey),
                                Effect.Message("Toprağın içinde bir şey parlıyor... Küçük bir anahtar!"),
                                Effect.Give(SmallKey), Effect.Set(GotKey)),
                            Rule(Condition.Always, Effect.Message("Sadece toprak ve kurumuş yapraklar.")),
                        },
                    },
                    new Hotspot
                    {
                        Id = Drawer, Name = "Çekmece",
                        Rules =
                        {
                            UseRule(SmallKey, Condition.IfNot(DrawerOpen),
                                Effect.Message("Anahtar tam oturdu! Çekmecede eski bir el feneri var."),
                                Effect.Take(SmallKey), Effect.Give(FlashlightEmpty), Effect.Set(DrawerOpen)),
                            Rule(Condition.IfNot(DrawerOpen), Effect.Message("Kilitli. Küçük bir anahtar deliği var.")),
                            Rule(Condition.Always, Effect.Message("Çekmece artık boş.")),
                        },
                    },
                    new Hotspot
                    {
                        Id = Bookshelf, Name = "Kitaplık",
                        Rules =
                        {
                            Rule(Condition.IfNot(GotBattery),
                                Effect.Message("Bir kitabı çektim, arkasından bir pil yuvarlandı!"),
                                Effect.Give(Battery), Effect.Set(GotBattery)),
                            Rule(Condition.Always, Effect.Message("Raf raf polisiye roman. Dedem gizemleri severdi.")),
                        },
                    },
                    new Hotspot
                    {
                        Id = DarkCorner, Name = "Karanlık Köşe",
                        WrongItemMessage = "Karanlıkta bununla bir şey göremem.",
                        Rules =
                        {
                            UseRule(Flashlight, Condition.IfNot(GotNote),
                                Effect.Message("Fenerin ışığında yerde yırtık bir kâğıt parçası buldum!"),
                                Effect.Give(Note), Effect.Set(GotNote)),
                            UseRule(Flashlight, Condition.Always, Effect.Message("Başka bir şey yok, sadece toz.")),
                            UseRule(FlashlightEmpty, Condition.Always, Effect.Message("Fenerin pili yok, yanmıyor.")),
                            Rule(Condition.Always, Effect.Message("Zifiri karanlık. Bir ışık olsa...")),
                        },
                    },
                    new Hotspot
                    {
                        Id = Clock, Name = "Duvar Saati",
                        Rules =
                        {
                            Rule(Condition.Always,
                                Effect.Message("Saat durmuş. Akrep tam 9'u, yelkovan tam 2'yi gösteriyor."),
                                Effect.Set(SawClock)),
                        },
                    },
                    new Hotspot
                    {
                        Id = Window, Name = "Pencere",
                        Rules = { Rule(Condition.Always, Effect.Dialogue(AylaDialogue)) },
                    },
                    new Hotspot
                    {
                        Id = Door, Name = "Kapı",
                        WrongItemMessage = "Kapıda anahtar deliği yok, sadece şifreli bir kilit var.",
                        Rules = { Rule(Condition.Always, Effect.CodeLock(DoorLock)) },
                    },
                },

                Combinations = new List<Combination>
                {
                    new Combination
                    {
                        ItemA = FlashlightEmpty, ItemB = Battery, Result = Flashlight,
                        Message = "Pili taktım. Fener yanıyor!",
                    },
                },

                Dialogues = new List<Dialogue> { AylaConversation() },

                CodeLocks = new List<CodeLockDef>
                {
                    new CodeLockDef
                    {
                        Id = DoorLock,
                        Title = "Kapı Kilidi",
                        Code = DoorCode,
                        ClueFlags = new[] { GotNote, AylaClockHint, SawClock },
                        WrongCodeMessage = "Kilit kırmızı yanıp söndü. Yanlış şifre.",
                        OnSuccess =
                        {
                            Effect.Message("Klik! Kilit açıldı."),
                            Effect.Win(),
                        },
                    },
                },
            };
        }

        private static Dialogue AylaConversation()
        {
            const string speaker = "Ayla";
            return new Dialogue
            {
                Id = AylaDialogue,
                Entries =
                {
                    new DialogueEntry { When = Condition.IfNot(MetAyla), NodeId = "intro" },
                    new DialogueEntry { NodeId = "hub" },
                },
                Nodes =
                {
                    new DialogueNode
                    {
                        Id = "intro", Speaker = speaker,
                        Text = "Hey, merhaba! Ben Ayla, karşı daireden. Orada mahsur mu kaldın?",
                        Choices =
                        {
                            new DialogueChoice { Text = "Evet! Çıkmama yardım eder misin?", Next = "hub", Effects = { Effect.Set(MetAyla) } },
                        },
                    },
                    new DialogueNode
                    {
                        Id = "hub", Speaker = speaker,
                        Text = "Ne sormak istersin?",
                        Choices =
                        {
                            new DialogueChoice { Text = "Bu oda kimin?", Next = "about" },
                            new DialogueChoice
                            {
                                Text = "Bir not buldum: \"4 _ _ 7\". Ortadaki rakamlar ne olabilir?",
                                When = Condition.If(GotNote),
                                Next = "clue",
                                Effects = { Effect.Set(AylaClockHint) },
                            },
                            new DialogueChoice
                            {
                                Text = "Kapıyı nasıl açabilirim?",
                                When = Condition.IfNot(GotNote),
                                Next = "door_hint",
                            },
                            new DialogueChoice { Text = "Görüşürüz.", Next = null },
                        },
                    },
                    new DialogueNode
                    {
                        Id = "about", Speaker = speaker,
                        Text = "Dedenin çalışma odası. Her şeyi saklamayı severdi, saksılara bile!",
                        Choices = { new DialogueChoice { Text = "İlginç...", Next = "hub" } },
                    },
                    new DialogueNode
                    {
                        Id = "door_hint", Speaker = speaker,
                        Text = "Deden şifreyi hep bir kâğıda yazardı. O kâğıt odada bir yerde olmalı. Karanlık yerlere de bak!",
                        Choices = { new DialogueChoice { Text = "Tamam, arayacağım.", Next = "hub" } },
                    },
                    new DialogueNode
                    {
                        Id = "clue", Speaker = speaker,
                        Text = "Deden hep \"Zaman her şeyi söyler\" derdi. Duvardaki saate bak: önce akrep, sonra yelkovan!",
                        Choices = { new DialogueChoice { Text = "Teşekkürler Ayla!", Next = "hub" } },
                    },
                },
            };
        }

        private static InteractionRule Rule(Condition when, params Effect[] effects) =>
            new InteractionRule { When = when, Effects = new List<Effect>(effects) };

        private static InteractionRule UseRule(string itemId, Condition when, params Effect[] effects) =>
            new InteractionRule { UsingItem = itemId, When = when, Effects = new List<Effect>(effects) };
    }
}
