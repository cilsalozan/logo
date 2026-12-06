using System.IO;
using Mystery.Game;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Mystery.EditorTools
{
    /// <summary>
    /// Ana sahneyi otomatik kurar: proje ilk açıldığında sahne yoksa oluşturur ve açar.
    /// Elle tekrar kurmak için menü: Mystery > Ana Sahneyi Yeniden Oluştur.
    /// </summary>
    [InitializeOnLoad]
    public static class MysterySceneSetup
    {
        private const string SceneFolder = "Assets/_Project/Scenes";
        private const string ScenePath = SceneFolder + "/Main.unity";
        private const string CheckedKey = "Mystery.SceneSetup.Checked";

        static MysterySceneSetup()
        {
            EditorApplication.delayCall += CreateIfMissing;
        }

        private static void CreateIfMissing()
        {
            if (SessionState.GetBool(CheckedKey, false)) return;
            SessionState.SetBool(CheckedKey, true);
            if (EditorApplication.isPlayingOrWillChangePlaymode) return;
            if (File.Exists(ScenePath)) return;

            Debug.Log("[Mystery] Ana sahne bulunamadı, oluşturuluyor: " + ScenePath);
            CreateMainScene();
        }

        [MenuItem("Mystery/Ana Sahneyi Yeniden Oluştur")]
        public static void CreateMainScene()
        {
            if (EditorApplication.isPlaying) return;
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;

            Directory.CreateDirectory(SceneFolder);
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);

            var cameraGo = new GameObject("Main Camera");
            cameraGo.tag = "MainCamera";
            var camera = cameraGo.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = Color.black;
            camera.orthographic = true;

            new GameObject("MysteryGame").AddComponent<MysteryGame>();

            EditorSceneManager.SaveScene(scene, ScenePath);
            EditorBuildSettings.scenes = new[] { new EditorBuildSettingsScene(ScenePath, true) };
            AssetDatabase.Refresh();
            Debug.Log("[Mystery] Ana sahne hazır. Play'e basarak oynayabilirsin.");
        }

        [MenuItem("Mystery/Kayıtlı Oyunu Sil")]
        public static void DeleteSave()
        {
            PlayerPrefs.DeleteKey("mystery.save.study_room");
            PlayerPrefs.Save();
            Debug.Log("[Mystery] Kayıt silindi.");
        }
    }
}
