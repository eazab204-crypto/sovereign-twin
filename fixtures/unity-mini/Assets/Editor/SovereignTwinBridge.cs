using System;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace Mini.Editor
{
    /// <summary>
    /// The Editor-side half of the bridge: one entry point, a JSON request file in,
    /// a JSON response file out. Called by the host with
    /// -batchmode -quit -projectPath . -executeMethod Mini.Editor.SovereignTwinBridge.Execute
    /// </summary>
    public static class SovereignTwinBridge
    {
        public static void Execute()
        {
            var request = Environment.GetEnvironmentVariable("SOVEREIGN_TWIN_REQUEST");
            var response = Environment.GetEnvironmentVariable("SOVEREIGN_TWIN_RESPONSE");
            if (string.IsNullOrEmpty(request) || string.IsNullOrEmpty(response))
            {
                Debug.LogError("SOVEREIGN_TWIN_REQUEST and SOVEREIGN_TWIN_RESPONSE must both be set");
                EditorApplication.Exit(2);
                return;
            }

            var body = File.ReadAllText(request);
            var reply = "{\"status\":\"unimplemented\",\"request\":" + body + "}";
            File.WriteAllText(response, reply);
            Debug.Log("sovereign-twin bridge: wrote " + response);
        }
    }
}
