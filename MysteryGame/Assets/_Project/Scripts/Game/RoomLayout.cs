using System.Collections.Generic;
using UnityEngine;

namespace Mystery.Game
{
    /// <summary>
    /// Tıklanabilir alanların ekrandaki yeri ve geçici (placeholder) rengi.
    /// Koordinatlar oda alanına göre oransaldır (0..1), böylece her ekran boyutunda aynı görünür.
    /// Gerçek çizimler gelince renk yerine Sprite kullanacağız.
    /// </summary>
    public struct HotspotLayout
    {
        public string Id;
        public Rect Area;   // x, y = sol alt köşe; width, height
        public Color Color;

        public HotspotLayout(string id, float x, float y, float w, float h, string hex)
        {
            Id = id;
            Area = new Rect(x, y, w, h);
            Color = UiKit.Hex(hex);
        }
    }

    public static class RoomLayout
    {
        public static readonly Color Wall = UiKit.Hex("#3B4A6B");
        public static readonly Color Floor = UiKit.Hex("#5A4636");
        public const float FloorHeight = 0.3f;

        public static readonly List<HotspotLayout> StudyRoom = new List<HotspotLayout>
        {
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Bookshelf,  0.04f, 0.22f, 0.20f, 0.68f, "#7A4E2D"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Clock,      0.29f, 0.66f, 0.09f, 0.20f, "#C9A44C"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Door,       0.42f, 0.22f, 0.16f, 0.64f, "#6B3F22"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Window,     0.65f, 0.52f, 0.20f, 0.32f, "#8EC5E8"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Drawer,     0.62f, 0.20f, 0.22f, 0.22f, "#946B45"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.Plant,      0.88f, 0.20f, 0.09f, 0.26f, "#3F8A4A"),
            new HotspotLayout(Mystery.Core.Content.StudyRoom.DarkCorner, 0.25f, 0.03f, 0.15f, 0.17f, "#151515"),
        };
    }
}
