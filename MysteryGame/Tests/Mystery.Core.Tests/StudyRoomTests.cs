using System.Linq;
using Mystery.Core;
using Mystery.Core.Content;
using Xunit;
using static Mystery.Core.Content.StudyRoom;

namespace Mystery.Core.Tests
{
    public class StudyRoomPuzzleTests
    {
        private static RoomSession NewSession() => new RoomSession(StudyRoom.Create());

        [Fact]
        public void Room_IsSolvable()
        {
            var solver = new RoomSolver(StudyRoom.Create());
            Assert.NotEmpty(solver.WinningStates);
        }

        [Fact]
        public void Room_HasNoDeadEnds()
        {
            // Oyuncu ne yaparsa yapsın, her zaman kazanmaya giden bir yol kalmalı.
            var solver = new RoomSolver(StudyRoom.Create());
            var deadEnds = solver.DeadEnds();
            Assert.True(deadEnds.Count == 0,
                "Çıkmaz durumlar: " + string.Join(" ; ", deadEnds.Select(d => d.Serialize())));
        }

        [Fact]
        public void Room_CannotBeWonWithoutTheClues()
        {
            // Kısa yol olmamalı: en kısa çözüm tüm zinciri gerektirir.
            var solver = new RoomSolver(StudyRoom.Create());
            Assert.True(solver.ShortestWinLength() >= 8, "En kısa çözüm: " + solver.ShortestWinLength());
            foreach (var win in solver.WinningStates)
            {
                Assert.True(win.HasFlag(GotNote));
                Assert.True(win.HasFlag(AylaClockHint));
                Assert.True(win.HasFlag(SawClock));
            }
        }

        [Fact]
        public void FullWalkthrough_Wins()
        {
            var s = NewSession();
            s.Interact(Plant);
            Assert.True(s.State.HasItem(SmallKey));

            s.Interact(Drawer, SmallKey);
            Assert.True(s.State.HasItem(FlashlightEmpty));
            Assert.False(s.State.HasItem(SmallKey));

            s.Interact(Bookshelf);
            var combine = s.Combine(Battery, FlashlightEmpty); // ters sıra da çalışmalı
            Assert.True(s.State.HasItem(Flashlight));
            Assert.Contains("Pili taktım. Fener yanıyor!", combine.Messages);

            s.Interact(DarkCorner, Flashlight);
            Assert.True(s.State.HasItem(Note));

            var talk = s.Interact(Window);
            Assert.Equal(AylaDialogue, talk.StartDialogueId);
            var d = s.StartDialogue(AylaDialogue);
            Assert.Equal("intro", d.Current.Id);
            d.Choose(0);
            var noteChoice = d.AvailableChoices.FindIndex(c => c.Text.Contains("4 _ _ 7"));
            Assert.True(noteChoice >= 0);
            d.Choose(noteChoice);
            Assert.True(s.State.HasFlag(AylaClockHint));

            s.Interact(Clock);
            var door = s.Interact(Door);
            Assert.Equal(DoorLock, door.OpenCodeLockId);

            var result = s.SubmitCode(DoorLock, "4927");
            Assert.True(result.Won);
            Assert.True(s.IsWon);
        }
    }

    public class RoomSessionTests
    {
        private static RoomSession NewSession() => new RoomSession(StudyRoom.Create());

        [Fact]
        public void PlantGivesKeyOnlyOnce()
        {
            var s = NewSession();
            var first = s.Interact(Plant);
            var second = s.Interact(Plant);
            Assert.True(first.StateChanged);
            Assert.False(second.StateChanged);
            Assert.Single(s.State.Inventory);
        }

        [Fact]
        public void LockedDrawer_WithoutKey_ShowsHint()
        {
            var o = NewSession().Interact(Drawer);
            Assert.Contains("Kilitli. Küçük bir anahtar deliği var.", o.Messages);
        }

        [Fact]
        public void UsingAnItemYouDoNotHave_DoesNothing()
        {
            var s = NewSession();
            var o = s.Interact(Drawer, SmallKey);
            Assert.Empty(o.Messages);
            Assert.False(s.State.HasFlag(DrawerOpen));
        }

        [Fact]
        public void WrongItemOnHotspot_ShowsHotspotSpecificMessage()
        {
            var s = NewSession();
            s.Interact(Plant);
            var o = s.Interact(Door, SmallKey);
            Assert.Contains("Kapıda anahtar deliği yok, sadece şifreli bir kilit var.", o.Messages);
        }

        [Fact]
        public void EmptyFlashlight_InDarkCorner_Explains()
        {
            var s = NewSession();
            s.Interact(Plant);
            s.Interact(Drawer, SmallKey);
            var o = s.Interact(DarkCorner, FlashlightEmpty);
            Assert.Contains("Fenerin pili yok, yanmıyor.", o.Messages);
            Assert.False(s.State.HasItem(Note));
        }

        [Fact]
        public void InvalidCombination_KeepsItems()
        {
            var s = NewSession();
            s.Interact(Plant);
            s.Interact(Bookshelf);
            var o = s.Combine(SmallKey, Battery);
            Assert.Contains("Bunlar birlikte bir işe yaramıyor.", o.Messages);
            Assert.True(s.State.HasItem(SmallKey));
            Assert.True(s.State.HasItem(Battery));
        }

        [Fact]
        public void WrongCode_DoesNotWin()
        {
            var s = NewSession();
            var o = s.SubmitCode(DoorLock, "1234");
            Assert.False(o.Won);
            Assert.False(s.IsWon);
            Assert.NotEmpty(o.Messages);
        }

        [Fact]
        public void Dialogue_NoteQuestion_HiddenUntilNoteFound()
        {
            var s = NewSession();
            var d = s.StartDialogue(AylaDialogue);
            d.Choose(0); // tanışma
            Assert.DoesNotContain(d.AvailableChoices, c => c.Text.Contains("4 _ _ 7"));
            Assert.Contains(d.AvailableChoices, c => c.Text.Contains("Kapıyı nasıl"));
        }

        [Fact]
        public void Dialogue_SecondTalk_SkipsIntro()
        {
            var s = NewSession();
            var d = s.StartDialogue(AylaDialogue);
            d.Choose(0);
            var again = s.StartDialogue(AylaDialogue);
            Assert.Equal("hub", again.Current.Id);
        }

        [Fact]
        public void Dialogue_GoodbyeEndsConversation()
        {
            var s = NewSession();
            var d = s.StartDialogue(AylaDialogue);
            d.Choose(0);
            var bye = d.AvailableChoices.FindIndex(c => c.Next == null);
            d.Choose(bye);
            Assert.True(d.IsFinished);
        }
    }

    public class ContentIntegrityTests
    {
        [Fact]
        public void AllReferencedIdsExist()
        {
            var room = StudyRoom.Create();
            var effects = room.Hotspots.SelectMany(h => h.Rules).SelectMany(r => r.Effects)
                .Concat(room.Dialogues.SelectMany(d => d.Nodes).SelectMany(n => n.Choices).SelectMany(c => c.Effects))
                .Concat(room.CodeLocks.SelectMany(c => c.OnSuccess))
                .ToList();

            foreach (var e in effects)
            {
                if (e.Type == EffectType.GiveItem || e.Type == EffectType.RemoveItem)
                    Assert.True(room.Item(e.Value) != null, "Tanımsız eşya: " + e.Value);
                if (e.Type == EffectType.StartDialogue)
                    Assert.True(room.Dialogue(e.Value) != null, "Tanımsız diyalog: " + e.Value);
                if (e.Type == EffectType.OpenCodeLock)
                    Assert.True(room.CodeLock(e.Value) != null, "Tanımsız kilit: " + e.Value);
            }

            foreach (var rule in room.Hotspots.SelectMany(h => h.Rules).Where(r => r.UsingItem != null))
                Assert.True(room.Item(rule.UsingItem) != null, "Tanımsız eşya: " + rule.UsingItem);

            foreach (var c in room.Combinations)
            {
                Assert.NotNull(room.Item(c.ItemA));
                Assert.NotNull(room.Item(c.ItemB));
                Assert.NotNull(room.Item(c.Result));
            }

            foreach (var d in room.Dialogues)
            {
                foreach (var e in d.Entries) Assert.True(d.Node(e.NodeId) != null, "Tanımsız düğüm: " + e.NodeId);
                foreach (var c in d.Nodes.SelectMany(n => n.Choices).Where(c => c.Next != null))
                    Assert.True(d.Node(c.Next) != null, "Tanımsız düğüm: " + c.Next);
            }
        }

        [Fact]
        public void EveryHotspotRespondsToAPlainClick()
        {
            var room = StudyRoom.Create();
            foreach (var h in room.Hotspots)
            {
                var o = new RoomSession(room).Interact(h.Id);
                Assert.True(o.Messages.Count > 0 || o.StartDialogueId != null || o.OpenCodeLockId != null,
                    h.Id + " tıklandığında hiçbir şey olmuyor");
            }
        }
    }

    public class GameStateTests
    {
        [Fact]
        public void SaveAndLoad_RoundTrips()
        {
            var a = new GameState();
            a.SetFlag("x");
            a.SetFlag("y");
            a.AddItem("key");
            a.AddItem("note");

            var b = new GameState();
            Assert.True(b.TryLoad(a.Serialize()));
            Assert.True(b.HasFlag("x") && b.HasFlag("y"));
            Assert.Equal(new[] { "key", "note" }, b.Inventory);
        }

        [Fact]
        public void EmptyState_RoundTrips()
        {
            var b = new GameState();
            Assert.True(b.TryLoad(new GameState().Serialize()));
            Assert.Empty(b.Inventory);
            Assert.Empty(b.Flags);
        }

        [Theory]
        [InlineData(null)]
        [InlineData("")]
        [InlineData("garbage")]
        [InlineData("v0|a|b")]
        public void BadSave_IsRejectedAndStateUntouched(string data)
        {
            var s = new GameState();
            s.AddItem("key");
            Assert.False(s.TryLoad(data));
            Assert.True(s.HasItem("key"));
        }

        [Fact]
        public void ChangedEvent_FiresOnlyOnRealChanges()
        {
            var s = new GameState();
            int count = 0;
            s.Changed += () => count++;
            s.AddItem("a");
            s.AddItem("a");
            s.SetFlag("f");
            s.SetFlag("f");
            s.RemoveItem("missing");
            Assert.Equal(2, count);
        }
    }
}
