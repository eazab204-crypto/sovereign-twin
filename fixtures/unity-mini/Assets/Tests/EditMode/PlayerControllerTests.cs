using NUnit.Framework;
using UnityEngine;

namespace Mini.Tests
{
    public class PlayerControllerTests
    {
        [Test]
        public void ThePrefabCarriesTheController()
        {
            var prefab = UnityEditor.AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Prefabs/Player.prefab");
            Assert.IsNotNull(prefab);
            Assert.IsNotNull(prefab.GetComponent<PlayerController>());
        }

        [Test]
        public void TheDefaultSpeedIsFive()
        {
            var prefab = UnityEditor.AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Prefabs/Player.prefab");
            Assert.AreEqual(5f, prefab.GetComponent<PlayerController>().speed);
        }
    }
}
