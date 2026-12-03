"""Publisher-pinned model files for SceneFlow’s first image and animation."""
MODELS = [
    ('Starting image', 'diffusion_models', 'qwen_image_2.1_int8_convrot.safetensors', 7256783064),
    ('Starting image', 'text_encoders', 'qwen3vl_8b_int8_convrot.safetensors', 9350798360),
    ('Starting image', 'vae', 'qwen_image_2.1_vae_bf16.safetensors', 675509688),
    ('Animation', 'diffusion_models', 'wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors', 14294742832),
    ('Animation', 'diffusion_models', 'wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors', 14294742832),
    ('Animation', 'text_encoders', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors', 6735906897),
    ('Animation', 'vae', 'wan_2.1_vae.safetensors', 253815318),
    ('Animation', 'loras', 'wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors', 1226977424),
    ('Animation', 'loras', 'wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors', 1226977424),
]

QWEN = ('Comfy-Org/Qwen-Image-2.1', '8150226f50722886a275fa08e7b1fdf961732502', '')
WAN = ('Comfy-Org/Wan-2.2', '4f64399f3bbdfb604a96e0f5e6584633482c9624', 'split_files/')
WAN_SHARED = ('Comfy-Org/Wan_2.1_ComfyUI_repackaged', 'b24762bae8fbcf83443d5fd76208638752f4b0c5', 'split_files/')
# SHA-256 from the publisher's LFS pointer for each file at the listed revision.
PINS = {
    'qwen_image_2.1_int8_convrot.safetensors':(QWEN,'4ab3fd2516ac19231e76236ad78ac3d8d3b75e9dfedeca5a258d8c1ab60e9788'),
    'qwen3vl_8b_int8_convrot.safetensors':(QWEN,'8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f'),
    'qwen_image_2.1_vae_bf16.safetensors':(QWEN,'bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9'),
    'wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors':(WAN,'6122e79d55e0f235698d11d657f3b196c5273c830da00b2b013c5a048d5e6a42'),
    'wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors':(WAN,'5471a457b6ac404202a5fbe6c11595a3d5641fc766b00f38763f72303fffc21e'),
    'umt5_xxl_fp8_e4m3fn_scaled.safetensors':(WAN_SHARED,'c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68'),
    'wan_2.1_vae.safetensors':(WAN_SHARED,'2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b'),
    'wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors':(WAN,'d176c808d6fc461999b68e321efcb7501b20b8c3797523ed0df14f7d1deff11e'),
    'wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors':(WAN,'024f21de095bc8fad9809ded3e9e49a2e170dcf27075da8145ba7d60d8aab7f9'),
}


def publisher_url(folder, name, action):
    (repo, revision, prefix), _ = PINS[name]
    return f'https://huggingface.co/{repo}/{action}/{revision}/{prefix}{folder}/{name}'
