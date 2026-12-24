using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Mini.Editor
{
    /// <summary>
    /// The Editor-side half of the bridge.
    ///
    /// Unity's supported non-interactive entry point is -executeMethod: the host starts the
    /// Editor with -batchmode -quit -projectPath . -executeMethod
    /// Mini.Editor.SovereignTwinBridge.Execute, and this method runs inside the Editor, with
    /// the project loaded and the asset database live. It reads a request file, does the one
    /// operation it was asked for, and writes a response file. Nothing is faked: an
    /// operation that cannot be done is reported as failed or unsupported with the reason.
    ///
    /// The two environment variables are SOVEREIGN_TWIN_REQUEST and SOVEREIGN_TWIN_RESPONSE,
    /// and the contract version is sovereign-twin/unity-bridge/1.
    /// </summary>
    public static class SovereignTwinBridge
    {
        private const string Contract = "sovereign-twin/unity-bridge/1";

        public static void Execute()
        {
            var requestPath = Environment.GetEnvironmentVariable("SOVEREIGN_TWIN_REQUEST");
            var responsePath = Environment.GetEnvironmentVariable("SOVEREIGN_TWIN_RESPONSE");
            if (string.IsNullOrEmpty(requestPath) || string.IsNullOrEmpty(responsePath))
            {
                Debug.LogError("SOVEREIGN_TWIN_REQUEST and SOVEREIGN_TWIN_RESPONSE must both be set");
                EditorApplication.Exit(2);
                return;
            }

            Dictionary<string, object> request;
            try
            {
                request = Json.Parse(File.ReadAllText(requestPath)) as Dictionary<string, object>;
                if (request == null)
                {
                    throw new FormatException("the request is not a JSON object");
                }
            }
            catch (Exception readFailure)
            {
                Write(responsePath, Failure("", "the request could not be read: "
                    + readFailure.Message));
                EditorApplication.Exit(2);
                return;
            }

            var operation = Field(request, "operation");
            var project = Field(request, "project");
            var parameters = request.ContainsKey("parameters")
                ? request["parameters"] as Dictionary<string, object>
                : null;

            var response = new Dictionary<string, object>
            {
                { "contract", Contract },
                { "request_id", Field(request, "request_id") },
                { "implementation", "unity-editor" },
                { "stand_in", false },
                { "unity_version", Application.unityVersion },
                { "project", project },
                { "diagnostics", new List<object>() },
            };

            var operations = new List<object>();
            var status = "failed";
            string error = "";
            try
            {
                if (Field(request, "contract") != Contract)
                {
                    throw new FormatException("the request names contract " + Field(request, "contract"));
                }

                switch (operation)
                {
                    case "project.info":
                        operations.Add(Ok(operation, ProjectInfo()));
                        status = "ok";
                        break;
                    case "scene.inspect":
                        operations.Add(Ok(operation, SceneInspect(parameters)));
                        status = "ok";
                        break;
                    case "prefab.inspect":
                        operations.Add(Ok(operation, PrefabInspect(parameters)));
                        status = "ok";
                        break;
                    case "model.import":
                        // The question an export cannot answer: does the Editor itself read
                        // this file, at this size, with this hierarchy and these materials?
                        operations.Add(Ok(operation, ModelImport(parameters)));
                        status = "ok";
                        break;
                    case "compile.check":
                    case "test.run":
                    case "build.run":
                    case "scene.modify":
                    case "asset.write":
                    case "editor.refresh":
                        operations.Add(Unsupported(operation,
                            operation + " is not implemented in this bridge yet. compile.check in "
                            + "particular is answered by the host: a batch run whose scripts do not "
                            + "compile cannot run this method at all, so the exit code and the Editor "
                            + "log are the evidence, not a claim from inside the Editor"));
                        status = "unsupported";
                        error = operation + " is not implemented in this bridge yet";
                        break;
                    default:
                        throw new FormatException("unknown operation " + operation);
                }
            }
            catch (Exception failure)
            {
                operations.Add(Failed(operation, failure.Message));
                status = "failed";
                error = failure.Message;
            }

            response["status"] = status;
            response["operations"] = operations;
            response["error"] = error;
            Write(responsePath, response);
            Debug.Log("sovereign-twin bridge: " + operation + " -> " + status);
            EditorApplication.Exit(status == "ok" ? 0 : 3);
        }

        // ------------------------------------------------------------- operations
        private static Dictionary<string, object> ProjectInfo()
        {
            var scenes = new List<object>();
            foreach (var entry in EditorBuildSettings.scenes)
            {
                scenes.Add(new Dictionary<string, object>
                {
                    { "path", entry.path },
                    { "enabled", entry.enabled },
                });
            }

            var assetPaths = AssetDatabase.GetAllAssetPaths();
            var counts = new Dictionary<string, object>();
            foreach (var path in assetPaths)
            {
                var extension = Path.GetExtension(path).ToLowerInvariant();
                if (string.IsNullOrEmpty(extension))
                {
                    continue;
                }
                counts[extension] = counts.ContainsKey(extension)
                    ? (int)counts[extension] + 1
                    : 1;
            }

            return new Dictionary<string, object>
            {
                { "unity_version", Application.unityVersion },
                { "data_path", Application.dataPath },
                { "product_name", Application.productName },
                { "company_name", Application.companyName },
                { "assets", assetPaths.Length },
                { "assets_by_extension", counts },
                { "build_scenes", scenes },
            };
        }

        private static Dictionary<string, object> SceneInspect(Dictionary<string, object> parameters)
        {
            var requested = parameters != null && parameters.ContainsKey("scene")
                ? Convert.ToString(parameters["scene"], CultureInfo.InvariantCulture)
                : "";
            var path = string.IsNullOrEmpty(requested) ? FirstScene() : requested;
            if (string.IsNullOrEmpty(path))
            {
                throw new InvalidOperationException("the project has no scene to inspect");
            }
            if (!File.Exists(path) && !File.Exists(Path.Combine(Directory.GetCurrentDirectory(), path)))
            {
                throw new FileNotFoundException("no scene at " + path);
            }

            var scene = EditorSceneManager.OpenScene(path, OpenSceneMode.Single);
            var objects = new List<object>();
            foreach (var root in scene.GetRootGameObjects())
            {
                Collect(root.transform, "", objects);
            }
            return new Dictionary<string, object>
            {
                { "path", scene.path },
                { "name", scene.name },
                { "is_dirty", scene.isDirty },
                { "root_count", scene.rootCount },
                { "objects", objects },
            };
        }

        private static Dictionary<string, object> PrefabInspect(Dictionary<string, object> parameters)
        {
            var requested = parameters != null && parameters.ContainsKey("prefab")
                ? Convert.ToString(parameters["prefab"], CultureInfo.InvariantCulture)
                : "";
            if (string.IsNullOrEmpty(requested))
            {
                throw new ArgumentException("prefab.inspect needs a prefab path");
            }
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(requested);
            if (prefab == null)
            {
                throw new FileNotFoundException("no prefab at " + requested);
            }
            var objects = new List<object>();
            Collect(prefab.transform, "", objects);
            return new Dictionary<string, object>
            {
                { "path", requested },
                { "name", prefab.name },
                { "objects", objects },
            };
        }

        private static string FirstScene()
        {
            foreach (var entry in EditorBuildSettings.scenes)
            {
                if (entry.enabled)
                {
                    return entry.path;
                }
            }
            var guids = AssetDatabase.FindAssets("t:Scene");
            return guids.Length > 0 ? AssetDatabase.GUIDToAssetPath(guids[0]) : "";
        }

        private static void Collect(Transform transform, string parentPath, List<object> objects)
        {
            var path = string.IsNullOrEmpty(parentPath) ? transform.name : parentPath + "/" + transform.name;
            var components = new List<object>();
            foreach (var component in transform.GetComponents<Component>())
            {
                if (component == null)
                {
                    components.Add(new Dictionary<string, object>
                    {
                        { "type", "MissingScript" },
                        { "class_id", 0 },
                    });
                    continue;
                }
                components.Add(new Dictionary<string, object>
                {
                    { "type", component.GetType().Name },
                    { "class_id", 0 },
                    { "properties", SerializedFields(component) },
                });
            }
            var position = transform.localPosition;
            objects.Add(new Dictionary<string, object>
            {
                { "name", transform.name },
                { "path", path },
                { "active", transform.gameObject.activeSelf },
                { "tag", transform.gameObject.tag },
                { "components", components },
                { "local_position", new Dictionary<string, object>
                    {
                        { "x", position.x }, { "y", position.y }, { "z", position.z },
                    }
                },
            });
            foreach (Transform child in transform)
            {
                Collect(child, path, objects);
            }
        }

        /// <summary>
        /// The serialized fields of one component, as the Editor itself reads them.
        ///
        /// Without this a hierarchy says which component is on an object but not what it is
        /// configured with, so a change to a field cannot be confirmed by the Editor - the
        /// demonstration could write a value and had nothing to check it against. Read
        /// through SerializedObject rather than reflection, because that is the view Unity
        /// serializes and the one a prefab override changes.
        /// </summary>
        private static Dictionary<string, object> SerializedFields(Component component)
        {
            var fields = new Dictionary<string, object>();
            SerializedObject serialized;
            try
            {
                serialized = new SerializedObject(component);
            }
            catch (Exception)
            {
                return fields;
            }
            var property = serialized.GetIterator();
            var enterChildren = true;
            while (property.NextVisible(enterChildren))
            {
                enterChildren = false;
                switch (property.propertyType)
                {
                    case SerializedPropertyType.Float:
                        fields[property.name] = property.floatValue;
                        break;
                    case SerializedPropertyType.Integer:
                        fields[property.name] = property.intValue;
                        break;
                    case SerializedPropertyType.Boolean:
                        fields[property.name] = property.boolValue;
                        break;
                    case SerializedPropertyType.String:
                        fields[property.name] = property.stringValue;
                        break;
                    case SerializedPropertyType.Enum:
                        fields[property.name] = property.intValue;
                        break;
                }
            }
            return fields;
        }

        // --------------------------------------------------------------- responses
        private static Dictionary<string, object> ModelImport(Dictionary<string, object> parameters)
        {
            var requested = parameters != null && parameters.ContainsKey("path")
                ? Convert.ToString(parameters["path"], CultureInfo.InvariantCulture)
                : "";
            if (string.IsNullOrEmpty(requested))
            {
                throw new ArgumentException("model.import needs a path inside the project");
            }
            AssetDatabase.Refresh();
            var importer = AssetImporter.GetAtPath(requested) as ModelImporter;
            if (importer == null)
            {
                throw new FileNotFoundException("nothing imported at " + requested
                    + ": the file has to be under Assets/ before the Editor can read it");
            }
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(requested);
            if (model == null)
            {
                throw new FileNotFoundException("no model at " + requested);
            }
            var instance = (GameObject)UnityEngine.Object.Instantiate(model);
            var renderers = instance.GetComponentsInChildren<Renderer>(true);
            var filters = instance.GetComponentsInChildren<MeshFilter>(true);
            var transforms = instance.GetComponentsInChildren<Transform>(true);

            var min = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
            var max = new Vector3(float.MinValue, float.MinValue, float.MinValue);
            foreach (var renderer in renderers)
            {
                min = Vector3.Min(min, renderer.bounds.min);
                max = Vector3.Max(max, renderer.bounds.max);
            }

            var structures = new List<object>();
            foreach (var child in transforms)
            {
                var record = new Dictionary<string, object>
                {
                    { "name", child.name },
                    { "depth", Depth(instance.transform, child) },
                };
                var filter = child.GetComponent<MeshFilter>();
                var renderer = child.GetComponent<Renderer>();
                if (filter != null && filter.sharedMesh != null)
                {
                    var mesh = filter.sharedMesh;
                    record["vertices"] = mesh.vertexCount;
                    record["submeshes"] = mesh.subMeshCount;
                    record["local_size_m"] = new List<object>
                    {
                        mesh.bounds.size.x, mesh.bounds.size.y, mesh.bounds.size.z,
                    };
                    record["lossy_scale"] = new List<object>
                    {
                        child.lossyScale.x, child.lossyScale.y, child.lossyScale.z,
                    };
                    if (renderer != null)
                    {
                        record["world_size_m"] = new List<object>
                        {
                            renderer.bounds.size.x, renderer.bounds.size.y, renderer.bounds.size.z,
                        };
                        var materials = new List<object>();
                        foreach (var material in renderer.sharedMaterials)
                        {
                            materials.Add(material != null ? material.name : "");
                        }
                        record["materials"] = materials;
                    }
                }
                structures.Add(record);
            }

            var result = new Dictionary<string, object>
            {
                { "asset_path", requested },
                { "name", instance.name },
                { "transform_count", transforms.Length },
                { "mesh_count", filters.Length },
                { "renderer_count", renderers.Length },
                { "size_m", renderers.Length == 0 ? (object)null : new List<object>
                    { max.x - min.x, max.y - min.y, max.z - min.z } },
                { "min_m", renderers.Length == 0 ? (object)null
                    : new List<object> { min.x, min.y, min.z } },
                { "max_m", renderers.Length == 0 ? (object)null
                    : new List<object> { max.x, max.y, max.z } },
                { "importer", new Dictionary<string, object>
                    {
                        { "global_scale", importer.globalScale },
                        { "use_file_scale", importer.useFileScale },
                        { "bake_axis_conversion", importer.bakeAxisConversion },
                    } },
                { "structures", structures },
            };
            UnityEngine.Object.DestroyImmediate(instance);
            return result;
        }

        private static int Depth(Transform root, Transform child)
        {
            var depth = 0;
            var walk = child;
            while (walk != null && walk != root)
            {
                depth += 1;
                walk = walk.parent;
            }
            return depth;
        }

        private static Dictionary<string, object> Ok(string operation, Dictionary<string, object> result)
        {
            return new Dictionary<string, object>
            {
                { "operation", operation }, { "status", "ok" },
                { "result", result }, { "error", "" },
            };
        }

        private static Dictionary<string, object> Unsupported(string operation, string reason)
        {
            return new Dictionary<string, object>
            {
                { "operation", operation }, { "status", "unsupported" },
                { "result", new Dictionary<string, object>() }, { "error", reason },
            };
        }

        private static Dictionary<string, object> Failed(string operation, string reason)
        {
            return new Dictionary<string, object>
            {
                { "operation", operation }, { "status", "failed" },
                { "result", new Dictionary<string, object>() }, { "error", reason },
            };
        }

        private static Dictionary<string, object> Failure(string operation, string reason)
        {
            return new Dictionary<string, object>
            {
                { "contract", Contract },
                { "request_id", "" },
                { "implementation", "unity-editor" },
                { "stand_in", false },
                { "unity_version", Application.unityVersion },
                { "status", "failed" },
                { "operations", new List<object> { Failed(operation, reason) } },
                { "diagnostics", new List<object>() },
                { "error", reason },
            };
        }

        private static void Write(string path, Dictionary<string, object> body)
        {
            File.WriteAllText(path, Json.Write(body), new UTF8Encoding(false));
        }

        private static string Field(Dictionary<string, object> body, string key)
        {
            return body != null && body.ContainsKey(key) && body[key] != null
                ? Convert.ToString(body[key], CultureInfo.InvariantCulture)
                : "";
        }
    }

    /// <summary>
    /// A small JSON reader and writer, because a Unity project should not gain a dependency
    /// for two files of JSON. It handles what the contract uses: objects, arrays, strings,
    /// numbers, booleans and null.
    /// </summary>
    internal static class Json
    {
        public static object Parse(string text)
        {
            var index = 0;
            var value = ReadValue(text, ref index);
            SkipWhitespace(text, ref index);
            if (index < text.Length)
            {
                throw new FormatException("trailing characters at " + index);
            }
            return value;
        }

        public static string Write(object value)
        {
            var builder = new StringBuilder();
            WriteValue(builder, value);
            return builder.ToString();
        }

        private static object ReadValue(string text, ref int index)
        {
            SkipWhitespace(text, ref index);
            if (index >= text.Length)
            {
                throw new FormatException("unexpected end of JSON");
            }
            var current = text[index];
            if (current == '{') return ReadObject(text, ref index);
            if (current == '[') return ReadArray(text, ref index);
            if (current == '"') return ReadString(text, ref index);
            if (current == 't' && Matches(text, index, "true")) { index += 4; return true; }
            if (current == 'f' && Matches(text, index, "false")) { index += 5; return false; }
            if (current == 'n' && Matches(text, index, "null")) { index += 4; return null; }
            return ReadNumber(text, ref index);
        }

        private static Dictionary<string, object> ReadObject(string text, ref int index)
        {
            var result = new Dictionary<string, object>();
            index++;  // {
            while (true)
            {
                SkipWhitespace(text, ref index);
                if (index < text.Length && text[index] == '}') { index++; return result; }
                var key = ReadString(text, ref index);
                SkipWhitespace(text, ref index);
                if (index >= text.Length || text[index] != ':')
                {
                    throw new FormatException("expected ':' at " + index);
                }
                index++;
                result[key] = ReadValue(text, ref index);
                SkipWhitespace(text, ref index);
                if (index < text.Length && text[index] == ',') { index++; continue; }
                if (index < text.Length && text[index] == '}') { index++; return result; }
                throw new FormatException("expected ',' or '}' at " + index);
            }
        }

        private static List<object> ReadArray(string text, ref int index)
        {
            var result = new List<object>();
            index++;  // [
            while (true)
            {
                SkipWhitespace(text, ref index);
                if (index < text.Length && text[index] == ']') { index++; return result; }
                result.Add(ReadValue(text, ref index));
                SkipWhitespace(text, ref index);
                if (index < text.Length && text[index] == ',') { index++; continue; }
                if (index < text.Length && text[index] == ']') { index++; return result; }
                throw new FormatException("expected ',' or ']' at " + index);
            }
        }

        private static string ReadString(string text, ref int index)
        {
            if (index >= text.Length || text[index] != '"')
            {
                throw new FormatException("expected a string at " + index);
            }
            index++;
            var builder = new StringBuilder();
            while (index < text.Length)
            {
                var current = text[index++];
                if (current == '"') return builder.ToString();
                if (current != '\\')
                {
                    builder.Append(current);
                    continue;
                }
                var escape = text[index++];
                switch (escape)
                {
                    case '"': builder.Append('"'); break;
                    case '\\': builder.Append('\\'); break;
                    case '/': builder.Append('/'); break;
                    case 'b': builder.Append('\b'); break;
                    case 'f': builder.Append('\f'); break;
                    case 'n': builder.Append('\n'); break;
                    case 'r': builder.Append('\r'); break;
                    case 't': builder.Append('\t'); break;
                    case 'u':
                        builder.Append((char)Convert.ToInt32(text.Substring(index, 4), 16));
                        index += 4;
                        break;
                    default:
                        throw new FormatException("unknown escape at " + index);
                }
            }
            throw new FormatException("unterminated string");
        }

        private static object ReadNumber(string text, ref int index)
        {
            var start = index;
            while (index < text.Length && "-+.0123456789eE".IndexOf(text[index]) >= 0)
            {
                index++;
            }
            var slice = text.Substring(start, index - start);
            double parsed;
            if (!double.TryParse(slice, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed))
            {
                throw new FormatException("not a number at " + start + ": " + slice);
            }
            return parsed;
        }

        private static bool Matches(string text, int index, string word)
        {
            return index + word.Length <= text.Length && text.Substring(index, word.Length) == word;
        }

        private static void SkipWhitespace(string text, ref int index)
        {
            while (index < text.Length && char.IsWhiteSpace(text[index]))
            {
                index++;
            }
        }

        private static void WriteValue(StringBuilder builder, object value)
        {
            if (value == null) { builder.Append("null"); return; }
            if (value is string) { WriteString(builder, (string)value); return; }
            if (value is bool) { builder.Append((bool)value ? "true" : "false"); return; }
            if (value is int || value is long) { builder.Append(Convert.ToString(value, CultureInfo.InvariantCulture)); return; }
            if (value is float || value is double)
            {
                builder.Append(Convert.ToDouble(value, CultureInfo.InvariantCulture)
                    .ToString("R", CultureInfo.InvariantCulture));
                return;
            }
            var dictionary = value as IDictionary<string, object>;
            if (dictionary != null)
            {
                builder.Append('{');
                var first = true;
                foreach (var pair in dictionary)
                {
                    if (!first) builder.Append(',');
                    first = false;
                    WriteString(builder, pair.Key);
                    builder.Append(':');
                    WriteValue(builder, pair.Value);
                }
                builder.Append('}');
                return;
            }
            var list = value as System.Collections.IEnumerable;
            if (list != null)
            {
                builder.Append('[');
                var first = true;
                foreach (var item in list)
                {
                    if (!first) builder.Append(',');
                    first = false;
                    WriteValue(builder, item);
                }
                builder.Append(']');
                return;
            }
            WriteString(builder, Convert.ToString(value, CultureInfo.InvariantCulture));
        }

        private static void WriteString(StringBuilder builder, string value)
        {
            builder.Append('"');
            foreach (var character in value)
            {
                switch (character)
                {
                    case '"': builder.Append("\\\""); break;
                    case '\\': builder.Append("\\\\"); break;
                    case '\n': builder.Append("\\n"); break;
                    case '\r': builder.Append("\\r"); break;
                    case '\t': builder.Append("\\t"); break;
                    default: builder.Append(character); break;
                }
            }
            builder.Append('"');
        }
    }
}
