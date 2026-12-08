using UnityEngine;

#if DEVELOPMENT_BUILD || UNITY_EDITOR
using UnityEngine.SceneManagement;
using UnityEngine.UI;
#endif

public sealed class OpenPlaytestSampleScene : MonoBehaviour
{
#if DEVELOPMENT_BUILD || UNITY_EDITOR
    [SerializeField] private OpenPlaytestAdapter adapter;
    [SerializeField] private Text titleLabel;
    [SerializeField] private Button bagButton;
    [SerializeField] private Button buggyButton;

    private void OnEnable()
    {
        bagButton.onClick.AddListener(OpenBag);
        buggyButton.onClick.AddListener(TriggerFault);
        adapter.RegisterAction("open_bag", _ =>
        {
            OpenBag();
            return new OpenPlaytestAdapter.ActionResult { ok = true, detail = "Opened bag" };
        });
        adapter.RegisterAction("reset_scene", _ =>
        {
            SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
            return new OpenPlaytestAdapter.ActionResult { ok = true, detail = "Reloaded active scene" };
        });
    }

    private void OnDisable()
    {
        bagButton.onClick.RemoveListener(OpenBag);
        buggyButton.onClick.RemoveListener(TriggerFault);
    }

    private void OpenBag()
    {
        titleLabel.text = "Bag opened";
    }

    private void TriggerFault()
    {
        Debug.LogError("UnitySampleError: simulated journal null ref");
    }
#endif
}
