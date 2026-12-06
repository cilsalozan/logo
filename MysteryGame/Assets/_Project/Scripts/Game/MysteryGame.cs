using System;
using System.Collections.Generic;
using Mystery.Core;
using Mystery.Core.Content;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace Mystery.Game
{
    /// <summary>
    /// Oyunun Unity tarafı: ekranı kurar, oyuncu dokunuşlarını RoomSession'a iletir,
    /// dönen sonuca göre mesaj / diyalog / şifre panelini gösterir.
    /// Kural mantığı burada DEĞİL, Mystery.Core içinde (orada test ediliyor).
    ///
    /// Kontroller (PC ve mobil aynı):
    ///   - Bir alana dokun: incele.
    ///   - Envanterden bir eşyaya dokun: eşyayı seç. Sonra bir alana dokun: eşyayı orada kullan.
    ///   - Eşya seçiliyken başka bir eşyaya dokun: ikisini birleştir.
    /// </summary>
    public sealed class MysteryGame : MonoBehaviour
    {
        private const float InventoryBarHeight = 0.17f;
        private const float HeaderHeight = 0.08f;
        private const float MessageSeconds = 4f;

        private RoomSession _session;
        private string _saveKey;
        private string _selectedItem;

        // Arayüz referansları
        private RectTransform _canvas;
        private RectTransform _inventoryRow;
        private Image _messagePanel;
        private Text _messageText;
        private float _messageHideAt;

        private GameObject _dialoguePanel;
        private Text _dialogueSpeaker;
        private Text _dialogueText;
        private RectTransform _dialogueChoices;
        private DialogueRunner _dialogue;

        private GameObject _codePanel;
        private Text _codeTitle;
        private Text _codeDisplay;
        private string _codeLockId;
        private string _codeInput = "";

        private GameObject _winPanel;

        private void Awake()
        {
            // Mobilde yatay ekran
            Screen.autorotateToPortrait = false;
            Screen.autorotateToPortraitUpsideDown = false;
            Screen.autorotateToLandscapeLeft = true;
            Screen.autorotateToLandscapeRight = true;
            Screen.orientation = ScreenOrientation.AutoRotation;

            var room = StudyRoom.Create();
            _saveKey = "mystery.save." + room.Id;
            _session = new RoomSession(room);

            EnsureEventSystem();
            BuildUi();

            bool loaded = _session.State.TryLoad(PlayerPrefs.GetString(_saveKey, ""));
            _session.State.Changed += OnStateChanged;

            RefreshInventory();
            if (_session.IsWon) ShowWin();
            else if (!loaded) ShowMessage(room.IntroText);
        }

        private void OnDestroy()
        {
            if (_session != null) _session.State.Changed -= OnStateChanged;
        }

        private void Update()
        {
            if (_messagePanel.gameObject.activeSelf && Time.unscaledTime >= _messageHideAt)
                _messagePanel.gameObject.SetActive(false);
        }

        // ------------------------------------------------------------------ Oyuncu eylemleri

        private void OnHotspotClicked(string hotspotId)
        {
            if (IsModalOpen) return;
            var outcome = _session.Interact(hotspotId, _selectedItem);
            _selectedItem = null;
            RefreshInventory();
            Handle(outcome);
        }

        private void OnItemClicked(string itemId)
        {
            if (IsModalOpen) return;

            if (_selectedItem == null)
            {
                _selectedItem = itemId;
                var def = _session.Room.Item(itemId);
                ShowMessage(def.Name + ": " + def.Description + "\n(Kullanmak için bir yere ya da başka bir eşyaya dokun.)");
            }
            else if (_selectedItem == itemId)
            {
                _selectedItem = null;
                HideMessage();
            }
            else
            {
                var outcome = _session.Combine(_selectedItem, itemId);
                _selectedItem = null;
                Handle(outcome);
            }
            RefreshInventory();
        }

        private void Handle(Outcome outcome)
        {
            if (outcome.Messages.Count > 0) ShowMessage(string.Join("\n", outcome.Messages));
            if (outcome.StartDialogueId != null) OpenDialogue(outcome.StartDialogueId);
            if (outcome.OpenCodeLockId != null) OpenCodeLock(outcome.OpenCodeLockId);
            if (outcome.Won) ShowWin();
        }

        private void OnStateChanged()
        {
            PlayerPrefs.SetString(_saveKey, _session.State.Serialize());
            PlayerPrefs.Save();
            RefreshInventory();
        }

        private void NewGame()
        {
            _selectedItem = null;
            _dialogue = null;
            _dialoguePanel.SetActive(false);
            _codePanel.SetActive(false);
            _winPanel.SetActive(false);
            _session.State.Reset();
            ShowMessage(_session.Room.IntroText);
        }

        private bool IsModalOpen => _dialoguePanel.activeSelf || _codePanel.activeSelf || _winPanel.activeSelf;

        // ------------------------------------------------------------------ Diyalog

        private void OpenDialogue(string dialogueId)
        {
            _dialogue = _session.StartDialogue(dialogueId);
            if (_dialogue == null || _dialogue.IsFinished) return;
            HideMessage();
            _dialoguePanel.SetActive(true);
            RenderDialogue();
        }

        private void RenderDialogue()
        {
            if (_dialogue == null || _dialogue.IsFinished)
            {
                _dialoguePanel.SetActive(false);
                _dialogue = null;
                return;
            }

            _dialogueSpeaker.text = _dialogue.Current.Speaker;
            _dialogueText.text = _dialogue.Current.Text;

            foreach (Transform child in _dialogueChoices) Destroy(child.gameObject);

            var choices = _dialogue.AvailableChoices;
            const float rowHeight = 1f / 4f;
            for (int i = 0; i < choices.Count; i++)
            {
                int index = i;
                var button = UiKit.Button("Choice" + i, _dialogueChoices, (i + 1) + ". " + choices[i].Text, 30,
                    UiKit.Hex("#2E3A55"), () => OnDialogueChoice(index));
                var label = button.GetComponentInChildren<Text>();
                label.alignment = TextAnchor.MiddleLeft;
                float top = 1f - i * rowHeight;
                ((RectTransform)button.transform).Anchor(0f, top - rowHeight + 0.02f, 1f, top - 0.02f);
            }
        }

        private void OnDialogueChoice(int index)
        {
            var outcome = _dialogue.Choose(index);
            RenderDialogue();
            if (outcome.Messages.Count > 0) ShowMessage(string.Join("\n", outcome.Messages));
        }

        // ------------------------------------------------------------------ Şifreli kilit

        private void OpenCodeLock(string lockId)
        {
            var def = _session.Room.CodeLock(lockId);
            if (def == null) return;
            _codeLockId = lockId;
            _codeInput = "";
            _codeTitle.text = def.Title;
            UpdateCodeDisplay();
            _codePanel.SetActive(true);
        }

        private void OnCodeKey(string key)
        {
            var def = _session.Room.CodeLock(_codeLockId);
            if (key == "<")
            {
                if (_codeInput.Length > 0) _codeInput = _codeInput.Substring(0, _codeInput.Length - 1);
            }
            else if (key == "OK")
            {
                var outcome = _session.SubmitCode(_codeLockId, _codeInput);
                _codeInput = "";
                if (outcome.Won) _codePanel.SetActive(false);
                Handle(outcome);
            }
            else if (_codeInput.Length < def.Code.Length)
            {
                _codeInput += key;
            }
            UpdateCodeDisplay();
        }

        private void UpdateCodeDisplay()
        {
            var def = _session.Room.CodeLock(_codeLockId);
            var shown = _codeInput.PadRight(def.Code.Length, '_');
            _codeDisplay.text = string.Join(" ", shown.ToCharArray());
        }

        // ------------------------------------------------------------------ Mesaj, envanter, kazanma

        private void ShowMessage(string text)
        {
            _messageText.text = text;
            _messagePanel.transform.SetAsLastSibling(); // açık panellerin de üstünde görünsün
            _messagePanel.gameObject.SetActive(true);
            _messageHideAt = Time.unscaledTime + MessageSeconds + text.Length * 0.03f;
        }

        private void HideMessage() => _messagePanel.gameObject.SetActive(false);

        private void ShowWin()
        {
            _codePanel.SetActive(false);
            _dialoguePanel.SetActive(false);
            _winPanel.SetActive(true);
        }

        private void RefreshInventory()
        {
            foreach (Transform child in _inventoryRow) Destroy(child.gameObject);

            var items = _session.State.Inventory;
            const int maxSlots = 8;
            const float slotWidth = 1f / maxSlots;
            for (int i = 0; i < items.Count && i < maxSlots; i++)
            {
                var itemId = items[i];
                bool selected = itemId == _selectedItem;
                var button = UiKit.Button("Item_" + itemId, _inventoryRow, _session.ItemName(itemId), 26,
                    selected ? UiKit.Hex("#E8B931") : UiKit.Hex("#4A5A80"), () => OnItemClicked(itemId));
                if (selected) button.GetComponentInChildren<Text>().color = Color.black;
                ((RectTransform)button.transform).Anchor(i * slotWidth, 0f, (i + 1) * slotWidth, 1f).Inset(8);
            }
        }

        // ------------------------------------------------------------------ Arayüzü kur

        private static void EnsureEventSystem()
        {
            if (FindAnyObjectByType<EventSystem>() != null) return;
            var go = new GameObject("EventSystem", typeof(EventSystem));
#if ENABLE_INPUT_SYSTEM && !ENABLE_LEGACY_INPUT_MANAGER
            // Proje yeni Input System kullanıyorsa onun UI modülünü ekle (paket bağımlılığı olmadan).
            var moduleType = Type.GetType("UnityEngine.InputSystem.UI.InputSystemUIInputModule, Unity.InputSystem");
            if (moduleType != null) go.AddComponent(moduleType);
#else
            go.AddComponent<StandaloneInputModule>();
#endif
        }

        private void BuildUi()
        {
            var canvasGo = new GameObject("Canvas", typeof(RectTransform));
            canvasGo.transform.SetParent(transform, false);
            var canvas = canvasGo.AddComponent<Canvas>();
            canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = canvasGo.AddComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(1920, 1080);
            scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.MatchWidthOrHeight;
            scaler.matchWidthOrHeight = 0.5f;
            canvasGo.AddComponent<GraphicRaycaster>();
            _canvas = (RectTransform)canvasGo.transform;

            BuildRoom();
            BuildHeader();
            BuildInventoryBar();
            BuildMessagePanel();
            BuildDialoguePanel();
            BuildCodePanel();
            BuildWinPanel();
        }

        private void BuildRoom()
        {
            var room = UiKit.Rect("Room", _canvas).Anchor(0, InventoryBarHeight, 1, 1 - HeaderHeight);
            UiKit.Panel("Wall", room, RoomLayout.Wall).rectTransform.Stretch();
            UiKit.Panel("Floor", room, RoomLayout.Floor).rectTransform.Anchor(0, 0, 1, RoomLayout.FloorHeight);

            foreach (var layout in RoomLayout.StudyRoom)
            {
                var hotspot = _session.Room.Hotspot(layout.Id);
                if (hotspot == null) continue;
                var id = layout.Id;
                var button = UiKit.Button("Hotspot_" + id, room, hotspot.Name, 30, layout.Color, () => OnHotspotClicked(id));
                button.GetComponentInChildren<Text>().gameObject.AddComponent<Outline>().effectColor = new Color(0, 0, 0, 0.8f);
                var a = layout.Area;
                ((RectTransform)button.transform).Anchor(a.xMin, a.yMin, a.xMax, a.yMax);
            }
        }

        private void BuildHeader()
        {
            var header = UiKit.Panel("Header", _canvas, UiKit.Hex("#1B2236")).rectTransform
                .Anchor(0, 1 - HeaderHeight, 1, 1);
            UiKit.Label("Title", header, _session.Room.Title, 36, TextAnchor.MiddleLeft, null, FontStyle.Bold)
                .rectTransform.Anchor(0.02f, 0, 0.7f, 1);
            UiKit.Button("NewGame", header, "Yeni Oyun", 28, UiKit.Hex("#8A3B3B"), NewGame)
                .GetComponent<RectTransform>().Anchor(0.84f, 0.15f, 0.98f, 0.85f);
        }

        private void BuildInventoryBar()
        {
            var bar = UiKit.Panel("InventoryBar", _canvas, UiKit.Hex("#1B2236")).rectTransform
                .Anchor(0, 0, 1, InventoryBarHeight);
            _inventoryRow = UiKit.Rect("Items", bar).Stretch().Inset(10);
        }

        private void BuildMessagePanel()
        {
            _messagePanel = UiKit.Panel("Message", _canvas, new Color(0, 0, 0, 0.82f));
            _messagePanel.rectTransform.Anchor(0.15f, 1 - HeaderHeight - 0.2f, 0.85f, 1 - HeaderHeight - 0.02f);
            _messagePanel.raycastTarget = false; // Mesaj, odaya dokunmayı engellemesin
            _messageText = UiKit.Label("Text", _messagePanel.transform, "", 32);
            _messageText.rectTransform.Stretch().Inset(16);
            _messagePanel.gameObject.SetActive(false);
        }

        private void BuildDialoguePanel()
        {
            var blocker = UiKit.Panel("Dialogue", _canvas, new Color(0, 0, 0, 0.6f));
            blocker.rectTransform.Stretch();
            _dialoguePanel = blocker.gameObject;

            var box = UiKit.Panel("Box", blocker.transform, UiKit.Hex("#141A2A")).rectTransform.Anchor(0.08f, 0.05f, 0.92f, 0.65f);

            // Yer tutucu portre
            var portrait = UiKit.Panel("Portrait", box, UiKit.Hex("#D98C6A")).rectTransform.Anchor(0.02f, 0.45f, 0.16f, 0.95f);
            UiKit.Label("Initial", portrait, "A", 90, TextAnchor.MiddleCenter, null, FontStyle.Bold).rectTransform.Stretch();

            _dialogueSpeaker = UiKit.Label("Speaker", box, "", 34, TextAnchor.UpperLeft, UiKit.Hex("#E8B931"), FontStyle.Bold);
            _dialogueSpeaker.rectTransform.Anchor(0.19f, 0.83f, 0.98f, 0.96f);
            _dialogueText = UiKit.Label("Text", box, "", 32, TextAnchor.UpperLeft);
            _dialogueText.rectTransform.Anchor(0.19f, 0.47f, 0.98f, 0.83f);

            _dialogueChoices = UiKit.Rect("Choices", box).Anchor(0.02f, 0.03f, 0.98f, 0.44f);
            _dialoguePanel.SetActive(false);
        }

        private void BuildCodePanel()
        {
            var blocker = UiKit.Panel("CodeLock", _canvas, new Color(0, 0, 0, 0.6f));
            blocker.rectTransform.Stretch();
            _codePanel = blocker.gameObject;

            var box = UiKit.Panel("Box", blocker.transform, UiKit.Hex("#2A2A2A")).rectTransform.Anchor(0.33f, 0.06f, 0.67f, 0.94f);
            _codeTitle = UiKit.Label("Title", box, "", 34, TextAnchor.MiddleCenter, null, FontStyle.Bold);
            _codeTitle.rectTransform.Anchor(0.05f, 0.88f, 0.85f, 0.98f);
            UiKit.Button("Close", box, "X", 34, UiKit.Hex("#8A3B3B"), () => _codePanel.SetActive(false))
                .GetComponent<RectTransform>().Anchor(0.86f, 0.89f, 0.97f, 0.98f);

            var display = UiKit.Panel("Display", box, UiKit.Hex("#0E1A0E")).rectTransform.Anchor(0.08f, 0.72f, 0.92f, 0.86f);
            _codeDisplay = UiKit.Label("Digits", display, "", 64, TextAnchor.MiddleCenter, UiKit.Hex("#5CFF7A"), FontStyle.Bold);
            _codeDisplay.rectTransform.Stretch();

            var keys = new List<string> { "1", "2", "3", "4", "5", "6", "7", "8", "9", "<", "0", "OK" };
            var pad = UiKit.Rect("Keypad", box).Anchor(0.08f, 0.03f, 0.92f, 0.69f);
            for (int i = 0; i < keys.Count; i++)
            {
                var key = keys[i];
                int col = i % 3, row = i / 3;
                var color = key == "OK" ? UiKit.Hex("#3B7A45") : key == "<" ? UiKit.Hex("#7A5A3B") : UiKit.Hex("#444444");
                UiKit.Button("Key_" + key, pad, key == "<" ? "Sil" : key == "OK" ? "Tamam" : key, 40, color, () => OnCodeKey(key))
                    .GetComponent<RectTransform>()
                    .Anchor(col / 3f, 1f - (row + 1) / 4f, (col + 1) / 3f, 1f - row / 4f).Inset(6);
            }
            _codePanel.SetActive(false);
        }

        private void BuildWinPanel()
        {
            var blocker = UiKit.Panel("Win", _canvas, new Color(0.05f, 0.08f, 0.12f, 0.95f));
            blocker.rectTransform.Stretch();
            _winPanel = blocker.gameObject;

            UiKit.Label("Title", blocker.transform, "Kaçtın!", 120, TextAnchor.MiddleCenter, UiKit.Hex("#E8B931"), FontStyle.Bold)
                .rectTransform.Anchor(0.1f, 0.55f, 0.9f, 0.8f);
            UiKit.Label("Sub", blocker.transform, "Dedenin çalışma odasının sırrını çözdün.", 40)
                .rectTransform.Anchor(0.1f, 0.42f, 0.9f, 0.55f);
            UiKit.Button("Again", blocker.transform, "Yeniden Oyna", 40, UiKit.Hex("#3B7A45"), NewGame)
                .GetComponent<RectTransform>().Anchor(0.38f, 0.2f, 0.62f, 0.32f);
            _winPanel.SetActive(false);
        }
    }
}
