using System;
using System.Collections.Generic;
using System.Linq;

namespace Mystery.Core
{
    /// <summary>
    /// Oyuncunun ilerlemesinin tamamı: hangi bayraklar (olaylar) gerçekleşti ve envanterde ne var.
    /// Unity'ye bağımlı değildir; bu sayede Unity dışında test edilebilir.
    /// </summary>
    public sealed class GameState
    {
        private const string SaveVersion = "v1";

        private readonly HashSet<string> _flags = new HashSet<string>();
        private readonly List<string> _inventory = new List<string>();

        /// <summary>Durum her değiştiğinde tetiklenir (arayüzü yenilemek ve kaydetmek için).</summary>
        public event Action Changed;

        public IReadOnlyList<string> Inventory => _inventory;
        public IEnumerable<string> Flags => _flags;

        public bool HasFlag(string flag) => _flags.Contains(flag);
        public bool HasItem(string itemId) => _inventory.Contains(itemId);

        public void SetFlag(string flag)
        {
            if (_flags.Add(flag)) Changed?.Invoke();
        }

        public void ClearFlag(string flag)
        {
            if (_flags.Remove(flag)) Changed?.Invoke();
        }

        public void AddItem(string itemId)
        {
            if (_inventory.Contains(itemId)) return;
            _inventory.Add(itemId);
            Changed?.Invoke();
        }

        public void RemoveItem(string itemId)
        {
            if (_inventory.Remove(itemId)) Changed?.Invoke();
        }

        public void Reset()
        {
            _flags.Clear();
            _inventory.Clear();
            Changed?.Invoke();
        }

        /// <summary>Basit, okunabilir kayıt formatı: "v1|bayrak1,bayrak2|esya1,esya2".</summary>
        public string Serialize()
        {
            var flags = string.Join(",", _flags.OrderBy(f => f, StringComparer.Ordinal));
            var items = string.Join(",", _inventory);
            return SaveVersion + "|" + flags + "|" + items;
        }

        /// <summary>Kaydı yükler. Bozuk ya da eski bir kayıtsa false döner ve durumu değiştirmez.</summary>
        public bool TryLoad(string data)
        {
            if (string.IsNullOrEmpty(data)) return false;
            var parts = data.Split('|');
            if (parts.Length != 3 || parts[0] != SaveVersion) return false;

            _flags.Clear();
            _inventory.Clear();
            foreach (var f in SplitList(parts[1])) _flags.Add(f);
            foreach (var i in SplitList(parts[2])) if (!_inventory.Contains(i)) _inventory.Add(i);
            Changed?.Invoke();
            return true;
        }

        /// <summary>Çözücü (solver) testleri için durumun benzersiz anahtarı.</summary>
        public string Key()
        {
            var items = string.Join(",", _inventory.OrderBy(i => i, StringComparer.Ordinal));
            return Serialize().Split('|')[1] + "|" + items;
        }

        public GameState Clone()
        {
            var copy = new GameState();
            foreach (var f in _flags) copy._flags.Add(f);
            copy._inventory.AddRange(_inventory);
            return copy;
        }

        private static IEnumerable<string> SplitList(string s) =>
            s.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
    }
}
