using UnityEngine;

namespace Mini
{
    /// <summary>Movement the scene and the prefab both point at by GUID.</summary>
    public class PlayerController : MonoBehaviour
    {
        public float speed = 5f;
        public float jumpHeight = 1.5f;
        public Transform cameraTransform;

        private Rigidbody body;

        private void Awake()
        {
            body = GetComponent<Rigidbody>();
        }

        private void Update()
        {
            var move = new Vector3(Input.GetAxis("Horizontal"), 0f, Input.GetAxis("Vertical"));
            transform.position += move * (speed * Time.deltaTime);

            if (cameraTransform != null)
            {
                cameraTransform.position = transform.position + new Vector3(0f, 3f, -6f);
            }
        }

        public void Jump()
        {
            if (body != null)
            {
                body.AddForce(Vector3.up * jumpHeight, ForceMode.Impulse);
            }
        }
    }
}
